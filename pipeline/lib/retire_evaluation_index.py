"""Retire rubric chunks in existing indexes, with no inference or rebuilding.

Hold the corpus lock across snapshot_search(), review edits and migrate_search().
Only the caller's replace callback can write files, including in a dry run.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Callable

from build_cross_index import CROSS_META, CROSS_NAME, EMB_BIN, SEARCH_INDEX, _validate_source_index
from build_search_index import source_fingerprint
from lib.review_sections import _RUBRIC

OFFLINE = "_search_index.offline.json"
OFFLINE_BIN = "_search_index_offline_emb.bin"


def _paths(docs):
    # Process authoritative indexes before offline copies, source topics before _cross.
    for folder in sorted(docs.iterdir(), key=lambda p: (p.name == CROSS_NAME, p.name)):
        if (folder.name.startswith(".") or folder.name in {"papers", "notes", "public"}
                or not folder.is_dir() or folder.is_symlink()):
            continue
        for name in (SEARCH_INDEX, OFFLINE):
            path = folder / name
            if path.is_file():
                yield path


def _sha(raw):
    return hashlib.sha256(raw).hexdigest()


def _json(data, *, sort=False):
    return json.dumps(data, ensure_ascii=False, sort_keys=sort, separators=(",", ":")).encode()


def _read(path):
    if path.is_symlink():
        raise ValueError(f"Refusing linked index: {path}")
    raw = path.read_bytes()
    index = json.loads(raw)
    try:
        mode = _validate_source_index(path.parent.name, index)
    except SystemExit as exc:
        raise ValueError(f"Invalid search index: {path}") from exc
    if any(not s or Path(s).name != s or s == ".." for s in index["papers"]):
        raise ValueError(f"Invalid paper slug: {path}")
    record = {"retrieval_mode": mode, "source_fingerprint": index.get("source_fingerprint"),
              "index_sha256": _sha(raw), "count": index["count"]}
    blob = None
    if mode == "hybrid":
        expected = OFFLINE_BIN if path.name == OFFLINE else EMB_BIN
        sidecar = path.with_name(expected)
        if index.get("emb_file") != expected or sidecar.is_symlink():
            raise ValueError(f"Unexpected embedding sidecar: {path}")
        blob = sidecar.read_bytes()
        if len(blob) != index["count"] * index["dim"]:
            raise ValueError(f"Embedding size mismatch: {path}")
        record["embedding_sha256"] = _sha(blob)
    return index, record, blob


def _fingerprint(docs, topic, index):
    options = index.get("source_options", {})
    if (not isinstance(options, dict) or set(options) - {"include_text", "include_personal_notes"}
            or any(type(v) is not bool for v in options.values())):
        raise ValueError(f"Invalid source options: {topic}")
    return source_fingerprint(topic, index["papers"], docs_dir=docs,
                              papers_dir=docs / "papers", **options)


def snapshot_search(docs: Path) -> dict:
    """Preflight all pairs and record which topic fingerprints were current."""
    before = {}
    for path in _paths(docs):
        index, record, blob = _read(path)
        fresh = None
        if path.name == SEARCH_INDEX and path.parent.name != CROSS_NAME:
            fresh = _fingerprint(docs, path.parent.name, index) == (
                record["source_fingerprint"], index.get("source_file_count"))
        before[path] = (record, fresh)
        del index, blob
    return before


def _cross_sources(index, sources):
    """Carry forward only the original topic set backed by matching input hashes."""
    entries = index.get("source_indexes")
    if (not entries or len(entries) != index.get("source_file_count")
            or _sha(_json(entries, sort=True)) != index.get("source_fingerprint")):
        return None
    updated = {}
    for topic, reference in entries.items():
        if topic not in sources:
            return None
        old, new = sources[topic]
        # A sparse merge of hybrid inputs doesn't consume or hash the sidecars.
        if index.get("retrieval_mode") == "bm25":
            old = {k: v for k, v in old.items() if k != "embedding_sha256"}
            new = {k: v for k, v in new.items() if k != "embedding_sha256"}
        if reference != old:
            return None
        updated[topic] = new
    return updated


def migrate_search(docs: Path, replace: Callable[[Path, bytes], None], *,
                   dry_run: bool = False, before: dict | None = None) -> dict:
    """Filter each JSON and binary as a pair. Use a collecting callback for dry_run.

    Without a pre-edit snapshot, never advance a topic's source fingerprint.
    Preserve stale offline and aggregate references instead of certifying them.
    """
    paths = list(_paths(docs))
    if before is not None and set(paths) != set(before):
        raise ValueError("Search index set changed during migration")
    stats = {"indexes": len(paths), "removed": 0, "changed": 0, "by_index": {}, "stale": []}
    sources = {}
    cross_sources = None
    for path in paths:
        index, old, blob = _read(path)
        topic = path.parent.name
        label = path.relative_to(docs).as_posix()
        if before is not None and old != before[path][0]:
            raise ValueError(f"Search index changed during migration: {label}")
        keep = [i for i, c in enumerate(index["chunks"])
                if not (c.get("section") == "Evaluation" and _RUBRIC.search(c["text"]))]
        current = dict(old)
        old_source_sha = index.get("source_index_sha256")
        if path.name == OFFLINE:
            base, migrated = sources.get(topic, ({}, {}))
            if (base and old_source_sha == base["index_sha256"]
                    and old["count"] == base["count"] and len(keep) == migrated["count"]
                    and old["source_fingerprint"] == base["source_fingerprint"]):
                index["source_index_sha256"] = migrated["index_sha256"]
                index["source_fingerprint"] = migrated["source_fingerprint"]
                if topic == CROSS_NAME and cross_sources is not None:
                    index["source_indexes"] = cross_sources
            else:
                stats["stale"].append(label)
        elif topic == CROSS_NAME:
            cross_sources = _cross_sources(index, sources)
            if cross_sources is not None:
                index["source_indexes"] = cross_sources
                index["source_fingerprint"] = _sha(_json(cross_sources, sort=True))
            else:
                stats["stale"].append(label)
        elif before is not None and before[path][1]:
            if not dry_run:
                index["source_fingerprint"], index["source_file_count"] = _fingerprint(
                    docs, topic, index)
        else:
            stats["stale"].append(label)

        removed = old["count"] - len(keep)
        stats["removed"] += removed
        stats["by_index"][label] = removed
        if removed:
            index["chunks"] = [index["chunks"][i] for i in keep]
            index["count"] = len(keep)
            if blob is not None:
                dim = index["dim"]
                data = b"".join(blob[i * dim:(i + 1) * dim] for i in keep)
                current["embedding_sha256"] = _sha(data)
                replace(path.with_name(index["emb_file"]), data)
                del data
        current.update(count=len(keep), source_fingerprint=index.get("source_fingerprint"))
        if removed or current != old or old_source_sha != index.get("source_index_sha256"):
            raw = _json(index)
            current["index_sha256"] = _sha(raw)
            replace(path, raw)
            stats["changed"] += 1
            del raw
        if path.name == SEARCH_INDEX:
            sources[topic] = old, current
            meta_path = path.with_name(CROSS_META)
            if topic == CROSS_NAME and meta_path.is_file() and not meta_path.is_symlink():
                meta = json.loads(meta_path.read_bytes())
                if meta.get("chunk_count") != len(keep):
                    meta["chunk_count"] = len(keep)
                    replace(meta_path, json.dumps(meta, ensure_ascii=False, indent=2).encode())
        del index, blob
    return stats
