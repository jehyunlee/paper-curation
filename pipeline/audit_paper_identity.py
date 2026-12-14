#!/usr/bin/env python3
"""Audit publication identifiers offline. Only --apply changes the index."""
from __future__ import annotations

import argparse
from contextlib import nullcontext
from datetime import datetime, timezone
import json
from pathlib import Path
import sys

if __package__:
    from .lib.atomic_io import atomic_write_bytes, atomic_write_json
    from .lib.corpus_store import INDEX_NAME, CorpusStoreError, corpus_index_lock, load_index_strict
    from .lib.paper_identity import duplicate_findings
    from .lib.doi_status import STATUSES, classify_doi
else:
    from lib.atomic_io import atomic_write_bytes, atomic_write_json
    from lib.corpus_store import INDEX_NAME, CorpusStoreError, corpus_index_lock, load_index_strict
    from lib.paper_identity import duplicate_findings
    from lib.doi_status import STATUSES, classify_doi


DEFAULT_PAPERS = Path(__file__).resolve().parents[1] / "docs" / "papers"


def _backup_path(papers: Path) -> Path:
    base = papers.parent.parent if papers.parent.name == "docs" else papers.parent
    now = datetime.now(timezone.utc)
    return (base / ".cache" / "paper-identity" / now.strftime("%Y-%m-%d")
            / f"{now:%H%M%S-%f}Z-{INDEX_NAME}")


def audit(papers_dir: Path, *, apply: bool = False) -> dict:
    papers = Path(papers_dir).expanduser().resolve()
    index = papers / INDEX_NAME
    if index.is_symlink() or not index.is_file():
        raise ValueError(f"Expected a regular corpus index at {index}")
    counts = dict.fromkeys(STATUSES, 0)
    changed = 0
    conflicts = []
    backup = None
    # A dry run must not even create the permanent corpus lock file.
    with corpus_index_lock(papers) if apply else nullcontext():
        rows = load_index_strict(papers)
        for row in rows:
            slug = row.get("slug")
            if not isinstance(slug, str) or slug in ("", ".", "..") or Path(slug).name != slug:
                raise ValueError("Invalid paper slug in index")
            status = classify_doi(row.get("doi"), papers / slug)
            counts[status] += 1
            if status == "conflict":
                conflicts.append(slug)
            verified = status == "verified"
            if row.get("doi_status") != status or row.get("doi_verified") is not verified:
                changed += 1
                row.update(doi_status=status, doi_verified=verified)
        collisions = duplicate_findings(rows, papers)
        if apply and changed:
            backup = _backup_path(papers)
            atomic_write_bytes(backup, index.read_bytes())
            atomic_write_json(index, rows)
    return {
        "mode": "apply" if apply else "dry-run", "total": len(rows),
        "counts": counts, "changed": changed, "conflicts": conflicts,
        "duplicates": collisions,
        "backup": str(backup) if backup else None,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--papers-dir", type=Path, default=DEFAULT_PAPERS)
    parser.add_argument("--apply", action="store_true",
                        help="Back up the index and update doi_status and doi_verified")
    args = parser.parse_args(argv)
    try:
        report = audit(args.papers_dir, apply=args.apply)
    except (OSError, ValueError, CorpusStoreError) as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
