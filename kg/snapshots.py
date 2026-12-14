"""Resolve a complete, immutable graph generation. Never fall back on a broken pointer."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re
import sqlite3
from contextlib import closing


def resolve(root: Path) -> Path:
    root = Path(root)
    pointer = root / "current.json"
    if pointer.is_symlink():
        raise ValueError("Unexpected graph pointer")
    if not pointer.exists():
        return root
    try:
        data = json.loads(pointer.read_bytes())
        version = data["snapshot_id"]
    except (OSError, TypeError, KeyError, ValueError) as exc:
        raise ValueError("Invalid graph pointer") from exc
    if not isinstance(version, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,100}", version):
        raise ValueError("Invalid graph version")
    path = root / "snapshots" / version
    if path.parent.is_symlink() or path.is_symlink() or not path.is_dir():
        raise ValueError("Missing graph generation")
    return path


def node_ids(graph):
    if not graph.get("metadata", {}).get("snapshot_id"):
        return {n["id"]: f"n{i}" for i, n in enumerate(graph["nodes"])}
    ids = {n["id"]: "n" + hashlib.sha256(n["id"].encode()).hexdigest()[:20] for n in graph["nodes"]}
    if len(set(ids.values())) != len(graph["nodes"]):
        raise ValueError("Graph identifier collision")
    return ids


def inputs(index, db):
    """Track committed metadata, SQLite WAL and the local evidence actually read."""
    index, db = Path(index), Path(db)
    here = Path(__file__).resolve().parent
    code = hashlib.sha256()
    for module in ("build_knowledge_graph", "snapshots", "graph_store", "relations", "byline",
                   "affiliations", "citations", "concepts", "recover_evidence", "doi_recovery", "../pipeline/lib/doi_status", "../pipeline/lib/connection_evidence",
                   "../pipeline/lib/evidence", "../pipeline/lib/doi", "../pipeline/lib/paper_identity",
                   "../pipeline/lib/author_identity"):
        code.update((here / (module + ".py")).read_bytes())
    def stamp(path):
        try:
            st = path.stat()
            return [st.st_size, st.st_mtime_ns, st.st_ino, st.st_ctime_ns]
        except FileNotFoundError:
            return None
    raw = index.read_bytes()
    fingerprints = hashlib.sha256()
    for item in json.loads(raw):
        slug = item["slug"]
        if not slug or Path(slug).name != slug or slug in {"..", "."}:
            raise ValueError("Invalid paper slug")
        folder = index.parent / slug
        for name in ("review.md", "text.md", "references.md", "bibliography.json"):
            fingerprints.update(str(stamp(folder / name)).encode())
    wal = stamp(Path(str(db) + "-wal"))
    return {"builder": code.hexdigest(), "index": hashlib.sha256(raw).hexdigest(), "db": stamp(db),
            "wal": wal if wal and wal[0] else None, "evidence": fingerprints.hexdigest()}


def _artifacts(folder):
    """Detect replaced/truncated output without reading hundreds of MB at startup."""
    result = {}
    for path in folder.rglob("*"):
        if path.is_symlink():
            raise ValueError("Unsafe graph artifact")
        if path.is_file() and path.name != "manifest.json":
            stat = path.stat()
            result[str(path.relative_to(folder))] = [stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns]
    return result


def _store_valid(folder, version):
    path = folder / "graph.sqlite3"
    if path.is_symlink() or not path.is_file():
        return False
    try:
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
            row = db.execute("SELECT metadata FROM snapshot").fetchone()
            db.execute("SELECT id,kind,digest,data FROM nodes LIMIT 1")
            db.execute("SELECT src,dst,relation,data FROM edges LIMIT 1")
            meta = json.loads(row[0]) if row else None
            return isinstance(meta, dict) and meta.get("snapshot_id") == version
    except (sqlite3.Error, TypeError, ValueError):
        return False


def freshness(root, index, db):
    try:
        root = Path(root).resolve()
        folder = resolve(root)
        meta = json.loads((folder / "metadata.json").read_bytes())
        if not isinstance(meta, dict):
            return "incomplete"
        if folder == root or meta.get("snapshot_id") != folder.name:
            return "legacy"
        manifest = json.loads((folder / "manifest.json").read_bytes())
        if (not isinstance(manifest, dict) or manifest.get("snapshot_id") != folder.name
                or manifest.get("files") != _artifacts(folder)
                or not _store_valid(folder, folder.name)):
            return "incomplete"
        catalog = json.loads((folder / "catalog.json").read_bytes())
        if (not isinstance(catalog, dict) or catalog.get("snapshot_id") != folder.name
                or not (folder / "graph.json").is_file()):
            return "incomplete"
        for entry in catalog["views"] + catalog["topics"]:
            path = (folder / entry["file"]).resolve()
            if not path.is_relative_to(folder / "views"):
                return "incomplete"
            if path.stat().st_size != entry["bytes"] or path.with_suffix(".json.gz").stat().st_size != entry["gzip_bytes"]:
                return "incomplete"
        return "fresh" if inputs(index, db) == meta.get("input_stamp") else "stale"
    except (OSError, KeyError, TypeError, ValueError):
        return "unavailable"


def publish(root, index, db, builder, write, *, force=False):
    """One atomic pointer change after validation. Prior snapshots stay available to open readers."""
    import fcntl
    import tempfile
    import uuid
    root = Path(root).resolve()
    parent = root / "snapshots"
    if parent.is_symlink() or (root / "current.json").is_symlink():
        raise ValueError("Unsafe snapshot destination")
    parent.mkdir(parents=True, exist_ok=True)
    with (parent / ".publish.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if not force and freshness(root, index, db) == "fresh":
            return resolve(root)
        stamp = inputs(index, db)
        graph = builder(index, db)
        version = uuid.uuid4().hex
        graph["metadata"].update(snapshot_id=version, input_stamp=stamp)
        dest = parent / version
        with tempfile.TemporaryDirectory(prefix=".build-", dir=parent) as tmp:
            staging = Path(tmp)
            write(staging, graph)
            if not _store_valid(staging, version):
                raise ValueError("Incomplete graph store")
            manifest = {"snapshot_id": version, "files": _artifacts(staging)}
            (staging / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
            if inputs(index, db) != stamp:
                raise ValueError("빌드 중 KG 입력이 변경되어 기존 생성본을 유지합니다. 다시 실행하세요.")
            staging.rename(dest)
        marker = parent / ("." + version + ".json")
        marker.write_text(json.dumps({"snapshot_id": version}) + "\n", encoding="utf-8")
        marker.replace(root / "current.json")
        return dest
