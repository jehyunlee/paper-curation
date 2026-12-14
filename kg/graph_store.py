"""Snapshot-local SQLite projection. Keep the archival JSON for interchange."""
from __future__ import annotations

from contextlib import closing
import json
from pathlib import Path
import re
import sqlite3

if __package__:
    from . import relations, snapshots
else:
    import relations, snapshots

DATABASE = "graph.sqlite3"
DIGEST_SECTION = re.compile(r"(?i)##\s+(?:essence|motivation|achievement|how|originality|limitation)\b")


def digest(path):
    try:
        with Path(path).open(encoding="utf-8") as stream:
            raw = stream.read(64000)
    except (OSError, UnicodeError):
        return ""
    sections = []
    for block in re.split(r"(?m)^(?=## )", raw):
        head, _, body = block.partition("\n")
        if DIGEST_SECTION.match(head):
            sections.append(" ".join(body.split())[:700])
    return " ".join(sections)[:4000].casefold()


def _review(papers, node):
    slug = node.get("slug", "")
    if not slug or Path(slug).name != slug or slug.startswith((".", "_")):
        return ""
    path = papers / slug / "review.md"
    return "" if path.parent.is_symlink() or path.is_symlink() else digest(path)


def _json(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def build(folder, graph):
    meta = graph["metadata"]
    ids = snapshots.node_ids(graph)
    papers = Path(meta["inputs"]["papers_index"]).parent
    with closing(sqlite3.connect(folder / DATABASE)) as db, db:
        db.executescript("""
            CREATE TABLE snapshot(metadata TEXT NOT NULL);
            CREATE TABLE nodes(id TEXT PRIMARY KEY, kind TEXT NOT NULL, data TEXT NOT NULL, digest TEXT NOT NULL);
            CREATE TABLE edges(src TEXT NOT NULL, dst TEXT NOT NULL, relation TEXT NOT NULL, data TEXT NOT NULL);
        """)
        db.execute("INSERT INTO snapshot VALUES(?)", (_json(meta),))
        db.executemany("INSERT INTO nodes VALUES(?,?,?,?)", (
            (ids[node["id"]], node["kind"], _json(node), _review(papers, node) if node["kind"] == "paper" else "")
            for node in graph["nodes"]))
        db.executemany("INSERT INTO edges VALUES(?,?,?,?)", (
            (ids[edge["source"]], ids[edge["target"]], edge["relation"], _json(edge))
            for edge in graph["edges"]))
        db.execute("CREATE INDEX outgoing ON edges(src,dst,relation)")
        db.execute("CREATE INDEX incoming ON edges(dst,src,relation)")
        db.execute("CREATE INDEX by_kind ON nodes(kind,id)")
        if db.execute("PRAGMA quick_check").fetchone() != ("ok",):
            raise ValueError("Graph store validation failed")


def _open(folder):
    path = Path(folder) / DATABASE
    if path.is_symlink() or not path.is_file():
        raise ValueError("Missing graph store")
    return sqlite3.connect(path.resolve().as_uri() + "?mode=ro&immutable=1", uri=True)


def metadata(db, version):
    row = db.execute("SELECT metadata FROM snapshot").fetchone()
    try:
        meta = json.loads(row[0]) if row else None
    except (ValueError, TypeError) as exc:
        raise sqlite3.DatabaseError("Unreadable KG metadata") from exc
    if not isinstance(meta, dict):
        raise sqlite3.DatabaseError("Missing KG metadata")
    if meta.get("snapshot_id") != version:
        raise ValueError("Mismatched KG store")
    return meta


def load(folder):
    """Read edges incrementally instead of holding the full JSON and a second copy."""
    with closing(_open(folder)) as db:
        meta = metadata(db, folder.name)
        nodes, digests = [], {}
        for key, data, text in db.execute("SELECT id,data,digest FROM nodes ORDER BY rowid"):
            nodes.append(json.loads(data))
            if text:
                digests[key] = text
    def links():
        with closing(_open(folder)) as db:
            for data, in db.execute("SELECT data FROM edges ORDER BY rowid"):
                yield json.loads(data)
    return {"metadata": meta, "nodes": nodes, "digests": digests, "edges": links()}


def evidence(root, version, source, target):
    """Only public KG evidence fields are exposed to the local inspector."""
    folder = snapshots.resolve(root)
    if folder == root or version != folder.name:
        raise LookupError("Stale snapshot")
    if any(not re.fullmatch(r"n[0-9a-f]{20}", value) for value in (source, target)):
        raise ValueError("Invalid identifier")
    allowed = {"relation", "relation_label", "direction_status", "reason", "topics", "provenance",
               "model", "generated_at", "confirmed", "doi", "line", "reference_number", "basis",
               "source_topics", "imported_at", "updated", "evidence_source"}
    edges = []
    with closing(_open(folder)) as db:
        metadata(db, version)
        for src, dst, data in db.execute(
                "SELECT src,dst,data FROM edges WHERE (src=? AND dst=?) OR (src=? AND dst=?) ORDER BY rowid",
                (source, target, target, source)):
            raw = relations.for_answer(json.loads(data))
            row = {key: value for key, value in raw.items() if key in allowed}
            row.update(source=src, target=dst)
            if raw.get("direction_status") not in (None, "supported", "neutral"):
                row["reason"] = "공개 시점이나 역방향 근거가 불확실하여 방향 판단을 보류했습니다."
            if raw.get("evidence") and raw.get("direction_status") in (None, "supported", "neutral"):
                row["evidence"] = {key: value for key, value in raw["evidence"].items()
                                   if key in {"quote", "section", "line", "provider", "prompt_version",
                                              "source_quote", "target_quote"}}
            if "papers" in raw:
                row["papers"] = raw["papers"]
            edges.append(row)
    if snapshots.resolve(root) != folder:
        raise LookupError("Stale snapshot")
    return dict(snapshot_id=version, edges=edges)
