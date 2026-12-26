"""Review new Zotero collection members using the shared, single-PDF path.

The first initialization is a baseline, never a backlog import. State is private
and durable. An interrupted review is only retried on explicit request.
"""
from __future__ import annotations

import argparse
from collections import Counter
from contextlib import contextmanager
from datetime import date, datetime, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "pipeline"))
import config_loader
import local_review
from lib import corpus_store, zotero_intake
from lib.dateutil import normalize_date

STATE_DIR = ROOT / ".cache" / "auto-review"
PAPERS = ROOT / "docs" / "papers"
FINISHED = {"registered", "duplicate"}
HELD = {"uncertain", "review_failed", "identity_conflict", "invalid_bundle"}
MAX_PER_RUN = 3


def provider():
    from lib.text_providers import REVIEW_MODELS, SUBSCRIPTION_REF
    if REVIEW_MODELS.get("anthropic") != "claude-sonnet-5-5":
        raise ValueError("review model changed")
    return dict(provider="anthropic", model="claude-sonnet-5-5", credential_ref=SUBSCRIPTION_REF)


def scope():
    topic = config_loader.get_intake_topic()
    collections = config_loader.load_config()["zotero"]["collections"]
    return topic, {k: collections[k] for k in config_loader.get_intake_members(topic)}


def today():
    return date.today().isoformat()


def _save(folder, data):
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=folder, delete=False) as file:
        json.dump(data, file, ensure_ascii=False, sort_keys=True)
        file.flush()
        os.fsync(file.fileno())
    os.replace(file.name, folder / "state.json")


@contextmanager
def locked(folder):
    if folder.resolve() != folder.absolute():
        raise ValueError("unsafe state folder")
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    if folder.stat().st_mode & 0o077 or folder.stat().st_uid != os.getuid():
        raise ValueError("unsafe state permissions")
    fd = os.open(folder / "run.lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "r+"):
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def initialize(folder):
    if (folder / "state.json").exists():
        raise ValueError("baseline already exists")
    topic, collections = scope()
    keys = zotero_intake.collection_keys(topic)
    baseline = sorted(zotero_intake.baseline(topic=topic, expected_collections=keys))
    state = dict(version=1, topic=topic, collections=collections, collection_keys=keys, baseline=baseline,
                 jobs={}, review=None, paused=False)
    _save(folder, state)
    return state


def read_state(folder):
    path = folder / "state.json"
    if path.is_symlink() or path.stat().st_mode & 0o077 or path.stat().st_uid != os.getuid():
        raise ValueError("unsafe state file")
    state = json.loads(path.read_bytes())
    if state["version"] != 1:
        raise ValueError("unexpected version")
    return state


def _fingerprint(token):
    return hashlib.sha256(token.encode()).hexdigest()


def _recover(papers, key, job):
    """Only recover our own interrupted reservation, never another writer's."""
    slug = job["slug"]
    saved = corpus_store._read_reservation(papers, slug)
    if saved and _fingerprint(saved["token"]) == job.get("owner"):
        corpus_store.cancel(papers, slug, saved["token"])
    if job["state"] == "cancel_pending":
        return job["after_cancel"]
    indexed = next((e for e in corpus_store.load_index_strict(papers)
                    if e.get("slug") == slug and e.get("zotero_item_key") == key), None)
    if indexed:
        return {"state": "kg_pending", "slug": slug}
    if corpus_store._complete_bundle(papers / slug):
        return {"state": "recover_bundle", "slug": slug}
    return {"state": "uncertain" if job["state"] == "reviewing" else "waiting"}


def paper_topics(topic, collections):
    """Topics for an item found in the intake scope's member collections.

    A union intake (``ai4s+scisci`` = ``ai4s`` ∪ ``scisci``) reviews an item
    once, but the paper belongs to every member collection it sits in *and*
    to the union: an item in "Science of Science" is ``scisci`` first, then
    ``ai4s+scisci``. Registering only the union hid such papers from their own
    collection's views. The first member is the primary topic.
    """
    members = config_loader.get_intake_members(topic)
    present = [m for m in members if m in set(collections)]
    if not present:
        raise ValueError(f"item is in none of the intake member collections of {topic}")
    return list(dict.fromkeys(present + [topic]))


def _register(papers, topic, row, identity, reservation):
    topics = paper_topics(topic, row["collections"])
    entry = dict(identity, authors=row["authors"], date=normalize_date(row["date"]),
                 topics=topics, primary_topic=topics[0], has_pdf=True, pdf_path=str(row["pdf_path"]),
                 zotero_item_key=row["key"], review_date=today())
    corpus_store.register(papers, reservation["slug"], reservation["token"], entry, defer_views=True)


def _review_one(folder, papers, state, row):
    key, jobs = row["key"], state["jobs"]
    before = jobs[key]
    identity = dict(key=key, title=row["title"], doi=row["doi"])
    reservation = corpus_store.reserve(papers, identity)
    slug, token = reservation["slug"], reservation["token"]
    registered = False
    try:
        if reservation["existing"]:
            jobs[key] = {"state": "duplicate", "slug": slug}
            return
        jobs[key] = dict(state="reserved", slug=slug, owner=_fingerprint(token))
        _save(folder, state)
        request = dict(schema_version=1, feature="review", **state["review"],
                       reservation_token=token, pdf_path=str(row["pdf_path"]),
                       output_dir=str(papers / slug), item=row["item"], overwrite=False)
        plan = local_review.run_request(request, execute=False)
        if plan["status"] == "exists":
            result = plan
        elif before["state"] == "recover_bundle" or corpus_store._complete_bundle(papers / slug):
            jobs[key] = dict(state="invalid_bundle", slug=slug)
            return
        elif plan["status"] != "ready":
            jobs[key] = {"state": plan["status"] if plan["status"] in {
                "needs-login", "needs-runtime", "insufficient-data"} else "preflight_failed"}
            return
        else:
            # An interrupted request may already have consumed subscription usage.
            jobs[key]["state"] = "reviewing"
            _save(folder, state)
            result = local_review.run_request(request, execute=True)
        if result["status"] not in {"completed", "exists"}:
            jobs[key] = dict(state="review_failed", slug=slug)
            return
        _register(papers, state["topic"], row, identity, reservation)
        registered = True
        jobs[key] = dict(state="kg_pending", slug=slug)
    finally:
        if not registered and corpus_store.slug_is_reserved(papers, slug):
            if jobs[key]["state"] not in {"reserved", "reviewing"}:
                jobs[key] = dict(state="cancel_pending", slug=slug, owner=_fingerprint(token),
                                 after_cancel=jobs[key])
                _save(folder, state)
            corpus_store.cancel(papers, slug, token)
            if jobs[key]["state"] == "cancel_pending":
                jobs[key] = jobs[key]["after_cancel"]
        _save(folder, state)


def _refresh(papers, job):
    """Finish like a manual review: related papers, then every published view.

    Connections are retried on their own until they succeed; a later view
    failure only retries the views.
    """
    if not job.get("connected"):
        from refresh_paper_connections import refresh_connections
        try:
            result = refresh_connections(job["slug"], views=False)
        except Exception as exc:
            job["error"] = f"connections: {type(exc).__name__}"
            return
        if result.get("status") != "completed":
            job["error"] = f"connections: {result.get('status')}"
            return
        job["connected"] = True
    from refresh_paper_views import refresh_paper_views
    report = refresh_paper_views(slugs=[job["slug"]], papers_dir=papers)
    if report["status"] == "completed":
        job.pop("error", None)
        job["state"] = "registered"
    else:
        job["error"] = "views"


def cycle(folder, papers, state):
    if state["paused"]:
        return
    if (state["topic"], state["collections"]) != scope():
        raise ValueError("collection scope changed")
    jobs = state["jobs"]
    if state["review"] and state["review"] != provider():
        raise ValueError("configured review model changed")
    for key, job in list(jobs.items()):
        if job["state"] in {"reserved", "reviewing", "cancel_pending"}:
            try:
                jobs[key] = job = _recover(papers, key, job)
            except corpus_store.CorpusStoreBusyError:
                continue
            _save(folder, state)
        if job["state"] == "kg_pending":
            _refresh(papers, job)
            _save(folder, state)
    exclude = set(state["baseline"]) | {k for k, job in jobs.items()
                                        if job["state"] in FINISHED | HELD | {"kg_pending", "cancel_pending", "reserved", "reviewing"}}
    rows = zotero_intake.discover(topic=state["topic"], exclude_keys=exclude,
                                  expected_collections=state["collection_keys"])
    attempts = 0
    for row in rows:
        key = row["key"]
        if key in exclude:
            continue
        exclude.add(key)
        if jobs.get(key, {}).get("state") != "recover_bundle":
            jobs[key] = {"state": row["status"]}
        if row["status"] != "ready" or not state["review"] or attempts >= MAX_PER_RUN:
            continue
        try:
            _review_one(folder, papers, state, row)
        except corpus_store.CorpusStoreError as exc:
            # Keep ownership and attempt state for recovery if registration or
            # cancellation lost a lock after the reservation was created.
            if jobs[key]["state"] in {"reserved", "reviewing", "recover_bundle", "cancel_pending"}:
                if isinstance(exc, corpus_store.CorpusStoreBusyError):
                    if (jobs[key]["state"] == "reviewing" or
                            jobs[key].get("after_cancel", {}).get("state") == "review_failed"):
                        attempts += 1
                    continue
                raise
            jobs[key] = {"state": "identity_conflict" if exc.code == "identity-conflict" else "busy"}
        if jobs[key]["state"] == "kg_pending":
            _refresh(papers, jobs[key])
            attempts += 1
        elif jobs[key]["state"] == "review_failed":
            attempts += 1
        _save(folder, state)
    _save(folder, state)


def summary(state):
    return dict(mode="paused" if state["paused"] else "automatic" if state["review"] else "detect_only",
                topic=state["topic"], baseline=len(state["baseline"]), review=state["review"],
                last_scan=state.get("last_scan"),
                held=[k for k,v in state["jobs"].items() if v["state"] in HELD],
                counts=dict(Counter(job["state"] for job in state["jobs"].values())))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_mutually_exclusive_group()
    actions.add_argument("--init", action="store_true", help="record current members, never review existing items")
    actions.add_argument("--enable", action="store_true", help="use Claude Code subscription for newly detected papers")
    actions.add_argument("--pause", action="store_true")
    actions.add_argument("--run", action="store_true", help="process one scheduled cycle")
    actions.add_argument("--status", action="store_true")
    actions.add_argument("--retry", metavar="ITEM_KEY", help="explicitly requeue a held item (uses subscription allowance)")
    args = parser.parse_args(argv)
    try:
        if args.status or not any(vars(args).values()):
            print(json.dumps(summary(read_state(STATE_DIR)), ensure_ascii=False))
            return 0
        with locked(STATE_DIR):
            state = initialize(STATE_DIR) if args.init else read_state(STATE_DIR)
            if args.enable:
                state.update(review=provider(), paused=False)
            elif args.pause:
                state["paused"] = True
            elif args.retry:
                if state["jobs"].get(args.retry, {}).get("state") not in HELD:
                    raise ValueError("no matching held item")
                state["jobs"][args.retry] = {"state": "waiting"}
            elif args.run:
                cycle(STATE_DIR, PAPERS, state)
                if not state["paused"]:
                    state["last_scan"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
            _save(STATE_DIR, state)
            print(json.dumps(summary(state), ensure_ascii=False))
    except BlockingIOError:
        print('{"status":"busy"}')
    except Exception as exc:
        # Neither PDF metadata, prompts, credentials nor runtime exceptions go to scheduled logs.
        print(json.dumps({"status": "failed", "reason": type(exc).__name__}), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
