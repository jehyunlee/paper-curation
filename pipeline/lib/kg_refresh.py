"""Offline KG publication for registered reviews and the curation batch."""
from __future__ import annotations

from contextlib import closing
from pathlib import Path
import json
import sys
import unicodedata


ROOT = Path(__file__).resolve().parents[2]


def command(papers: Path) -> list[str]:
    """Use the launcher's atomic, change-aware publisher for this corpus."""
    base = papers.parent.parent
    return [sys.executable, str(ROOT / "kg" / "build_knowledge_graph.py"), "--refresh",
            "--index", str(papers / "_papers_index.json"),
            "--db", str(base / ".cache" / "bibliography.sqlite3"), "--output", str(base / "kg")]


def verify(papers: Path, slugs=()) -> str:
    """Require a fresh active graph and the reviewed papers in its search store."""
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from kg import graph_store, snapshots

    base = papers.parent.parent
    folder = base / "kg"
    database = base / ".cache" / "bibliography.sqlite3"
    if not database.is_file():
        raise ValueError("bibliography is missing after ingest")
    version = snapshots.resolve(folder)
    state = snapshots.freshness(folder, papers / "_papers_index.json", database)
    if state != "fresh":
        raise ValueError(f"KG publication is {state}, retry the local refresh")
    required = {unicodedata.normalize("NFC", slug) for slug in slugs}
    if required:
        with closing(graph_store._open(version)) as db:
            for data, in db.execute("SELECT data FROM nodes WHERE kind='paper'"):
                required.discard(unicodedata.normalize("NFC", json.loads(data)["slug"]))
                if not required:
                    break
        if required:
            raise ValueError(f"{len(required)} reviewed paper(s) missing from the KG search store")
    if snapshots.resolve(folder) != version:
        raise ValueError("active KG changed during publication verification")
    return version.name
