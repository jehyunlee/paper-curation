"""Add a topic to already-reviewed papers that sit in a Zotero collection.

A paper is reviewed once, under the topic whose collection brought it in.
When a later collection (e.g. a conference set) gathers papers that were
reviewed under another topic, this tool makes them members of the new topic
without re-reviewing them: the topic is appended to each paper's ``topics``
in ``_papers_index.json``; ``primary_topic`` and existing classifications are
left untouched. The topic's own views (classification, related papers, index,
search) are then built by the usual topic post-processing.

Papers are matched by Zotero item key — ``zotero_item_key`` in the index or
the ``zotero.key`` recorded in the paper's ``bibliography.json`` sidecar.
Collection items with no reviewed paper are reported, not created.

Usage:
  PYTHONUTF8=1 python pipeline/add_topic_members.py --topic ai4s-neurips2026 --dry-run
  PYTHONUTF8=1 python pipeline/add_topic_members.py --topic ai4s-neurips2026 \
      --collection AI4S-NeurIPS2026
"""

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from config_loader import PAPERS_DIR, _resolve_collection_value, get_collection_key
from lib.atomic_io import atomic_write_json
from lib.corpus_store import corpus_index_lock, index_path, load_index_strict

SIDECAR_NAME = "bibliography.json"


def sidecar_zotero_key(slug_dir):
    """Zotero item key recorded at review time, or "" when unavailable."""
    try:
        with open(os.path.join(slug_dir, SIDECAR_NAME), encoding="utf-8") as f:
            payload = json.load(f)
    except (OSError, ValueError):
        return ""
    zotero = payload.get("zotero") if isinstance(payload, dict) else None
    key = zotero.get("key") if isinstance(zotero, dict) else ""
    return key if isinstance(key, str) else ""


def paper_keys(index, papers_dir):
    """slug → Zotero item key (index field first, sidecar as fallback)."""
    keys = {}
    for entry in index:
        slug = entry.get("slug")
        if not slug:
            continue
        key = entry.get("zotero_item_key") or sidecar_zotero_key(os.path.join(papers_dir, slug))
        if key:
            keys[slug] = key
    return keys


def plan_membership(index, slug_keys, item_keys, topic):
    """Decide which papers gain ``topic``.

    Returns ``{"add": [slug], "already": [slug], "unreviewed": [key]}``.
    """
    wanted = set(item_keys)
    add, already, matched = [], [], set()
    for entry in index:
        slug = entry.get("slug")
        key = slug_keys.get(slug)
        if not key or key not in wanted:
            continue
        matched.add(key)
        (already if topic in (entry.get("topics") or []) else add).append(slug)
    unreviewed = [k for k in item_keys if k not in matched]
    return {"add": sorted(add), "already": sorted(already), "unreviewed": unreviewed}


def apply_membership(index, slugs, topic):
    """Append ``topic`` to each listed paper's topics; returns the count changed."""
    targets = set(slugs)
    changed = 0
    for entry in index:
        if entry.get("slug") not in targets:
            continue
        topics = list(entry.get("topics") or [])
        if topic in topics:
            continue
        if not topics and entry.get("primary_topic"):
            topics = [entry["primary_topic"]]
        entry["topics"] = topics + [topic]
        changed += 1
    return changed


def fetch_item_keys(collection_key):
    from sync_zotero import fetch_zotero_items
    return [item["key"] for item in fetch_zotero_items(collection_key)]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--topic", required=True)
    parser.add_argument("--collection",
                        help="Zotero collection name or key (default: config zotero.collections[topic])")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)

    collection = (_resolve_collection_value(args.collection) if args.collection
                  else get_collection_key(args.topic))
    if not collection:
        parser.error(f"no collection for topic {args.topic!r}; pass --collection")

    item_keys = fetch_item_keys(collection)
    if not item_keys:
        raise SystemExit(f"collection {collection} returned no items; refusing to continue")
    papers_dir = str(PAPERS_DIR)
    with corpus_index_lock(papers_dir):
        index = load_index_strict(papers_dir)
        plan = plan_membership(index, paper_keys(index, papers_dir), item_keys, args.topic)
        print(f"collection {collection}: {len(item_keys)} items")
        print(f"  add topic {args.topic!r}: {len(plan['add'])} papers")
        print(f"  already members: {len(plan['already'])}")
        print(f"  no reviewed paper: {len(plan['unreviewed'])}")
        for key in plan["unreviewed"]:
            print(f"    - {key}")
        if args.dry_run or not plan["add"]:
            return 0
        changed = apply_membership(index, plan["add"], args.topic)
        atomic_write_json(str(index_path(papers_dir)), index)
    print(f"updated {changed} papers in {index_path(papers_dir)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
