"""Archive final Zotero deletions and publish versioned peer receipts under the index lock."""
from __future__ import annotations

import hashlib
import json
import os
import tempfile
import unicodedata
from contextlib import ExitStack
from datetime import datetime, timezone
from pathlib import Path

from lib.corpus_store import (
    RESERVATION_NAME, CorpusStoreBusyError, CorpusStoreError, _slug_dir, corpus_index_lock,
)


def _json(value):
    return json.dumps(value, ensure_ascii=False, indent=2).encode()


def _replace(path, data):
    # A unique sibling avoids touching another writer's .tmp or following a link.
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=".zotero-")
    try:
        with os.fdopen(fd, "wb") as output:
            output.write(data)
            output.flush()
            if path.exists():
                os.fchmod(output.fileno(), path.stat().st_mode & 0o777)
            os.fsync(output.fileno())
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


def _restore(path, expected, old):
    if path.is_symlink() or path.read_bytes() != expected:
        raise CorpusStoreError(f"Concurrent change during rollback: {path.name}")
    if old is None:
        path.unlink()
    else:
        _replace(path, old)


def _publish(rollback, path, old, data):
    if path.is_symlink() or (path.read_bytes() if path.exists() else None) != old:
        raise CorpusStoreBusyError(f"Changed during Zotero sync: {path.name}")
    _replace(path, data)
    rollback.callback(_restore, path, data, old)


def _move(source, destination):
    if source.is_symlink() or os.path.lexists(destination):
        raise CorpusStoreError(f"Review archive conflict: {destination.name}")
    source.rename(destination)


def _archive(rollback, papers, removed):
    root = papers.parent.parent if papers.parent.name == "docs" else papers.parent
    cache = root / ".cache"
    history = cache / "kg-peer" / "history"
    ledger = cache / "kg-review-deletions"
    for directory in (cache, history.parent, history, ledger):
        if directory.is_symlink():
            raise CorpusStoreError("Invalid peer storage path")
        directory.mkdir(mode=0o700, exist_ok=True)
    backup = Path(tempfile.mkdtemp(prefix="zotero-", dir=history))
    (backup / "deleted").mkdir()
    (backup / "old-receipts").mkdir()
    (backup / "rows.json").write_bytes(_json(removed))
    receipts = {}
    for row in removed:
        slug = row["slug"]
        folder = _slug_dir(papers, slug)
        target = ledger / (hashlib.sha256(slug.encode()).hexdigest() + ".json")
        # A restored row can still have a stale marker. Never reactivate that
        # marker, even for index-only deletions without a review.
        if os.path.lexists(target):
            previous = backup / "old-receipts" / target.name
            if not target.is_file():
                raise CorpusStoreError("Invalid deletion receipt")
            _move(target, previous)
            rollback.callback(_move, previous, target)
        if not folder.exists():
            continue
        review = folder / "review.md"
        if (not folder.is_dir() or os.path.lexists(folder / RESERVATION_NAME)
                or review.is_symlink() or (review.exists() and not review.is_file())):
            raise CorpusStoreError(f"Review unavailable for deletion: {slug}")
        archived = backup / "deleted" / slug
        _move(folder, archived)
        rollback.callback(_move, archived, folder)
        review = archived / "review.md"
        body = review.read_bytes() if review.exists() else b""
        if not body.strip():
            continue
        canonical = json.dumps(row, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
        receipts[target] = _json({
            "slug": slug, "source": "zotero-final", "action": "delete",
            "deleted_at": datetime.now(timezone.utc).isoformat(),
            "version": [hashlib.sha256(body).hexdigest(), hashlib.sha256(canonical).hexdigest()],
        })
    return receipts


def publish_changes(index: Path, original: bytes, papers, removed, classification=None):
    """Called from both standalone sync and pipelines already holding the operation lock."""
    slugs = [unicodedata.normalize("NFC", row["slug"]).casefold() for row in papers + removed]
    if len(set(slugs)) != len(slugs):
        raise CorpusStoreError("Duplicate paper slug")
    if (index.parent.is_symlink() or index.parent.parent.is_symlink()
            or (index.parent / "._papers_index.json.flock").is_symlink()):
        raise CorpusStoreError("Invalid papers directory")
    with corpus_index_lock(index.parent), ExitStack() as rollback:
        if index.is_symlink() or index.read_bytes() != original:
            raise CorpusStoreBusyError("Paper index changed while fetching Zotero")
        receipts = _archive(rollback, index.parent.resolve(), removed) if removed else {}
        if classification:
            path, before, updated = classification
            _publish(rollback, path, before, _json(updated))
        _publish(rollback, index, original, _json(papers))
        for path, data in receipts.items():
            _publish(rollback, path, None, data)
        rollback.pop_all()
    return len(receipts)
