"""
Global paper connections management.

All topics share a single global connections file (docs/papers/_global_connections.json).
Topic-specific _paper_connections.json files are derived from global by filtering.

This ensures cross-topic connections are preserved regardless of execution order.

Connections are selected by embedding/BM25 retrieval (``lib.related``): every
stored edge has ``basis == "embedding"``. New explanations compare both original
papers and retain the generating model, exact quotes, and an independently
worded reverse. Older neutral embedding entries remain readable; retired
``model``/``metadata``-basis entries are not retrieval-backed and are discarded.

The global file stores the *raw, directional* edges exactly as generated (one
``source_topic``-tagged entry per A→B). The per-topic ``_paper_connections.json``
files — which every renderer consumes — are derived as a **bidirectional,
per-target-deduped** view: each A→B edge supplies its explicit B→A explanation, and a
paper connected for several reasons appears once with all reasons listed. See
:func:`make_bidirectional_deduped`.
"""

import json
import os
from collections import OrderedDict

from lib.atomic_io import atomic_write_json
from lib.connection_evidence import source_topics

PAPERS_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))), "docs", "papers")
GLOBAL_CONN_PATH = os.path.join(PAPERS_DIR, "_global_connections.json")

# For legacy neutral entries without an explicit reverse explanation, the relation
# must be re-expressed from B's point of view. The stored relation describes how
# the *target* relates to the *source* (A→B "foundation" means "B is a
# foundation for A"). Flipping the direction therefore flips the relation:
#   A→B foundation  ⇒  B→A extension   (A builds on / extends B)
#   A→B extension   ⇒  B→A foundation  (B is the basis A extends)
#   A→B application ⇒  B→A foundation  (B is the method A applies)
#   alternative / counterpoint are mutual ⇒ unchanged.
REVERSE_RELATION = {
    "foundation": "extension",
    "extension": "foundation",
    "application": "foundation",
    "alternative": "alternative",
    "counterpoint": "counterpoint",
    "related": "alternative",
}

# Canonical display/sort priority for relations (also used to pick the "primary"
# relation when one paper is connected for several reasons).
REL_ORDER = {"foundation": 0, "alternative": 1, "extension": 2,
             "application": 3, "counterpoint": 4}


def _normalize_relation(relation):
    return "alternative" if relation == "related" else relation


def _entry_reasons(entry):
    """Normalize a connection entry to reason dictionaries.

    Accepts both the new multi-reason schema (``reasons: [{relation, reason}]``)
    and the legacy single ``relation``/``reason`` fields.
    """
    rs = entry.get("reasons")
    if isinstance(rs, list) and rs:
        # The header mirrors one claim. Only the target and retrieval basis
        # belong to the whole pair. Never borrow another claim's proof or reverse.
        shared = {key: entry[key] for key in ("slug", "basis") if key in entry}
        primary = _normalize_relation(entry.get("relation") or "alternative")
        result = []
        for reason in rs:
            relation = _normalize_relation(reason.get("relation") or "alternative")
            same = (relation == primary and reason.get("reason") == entry.get("reason")
                    and reason.get("model", entry.get("model")) == entry.get("model")
                    and all(reason[key] == entry[key]
                            for key in ("evidence", "reverse", "source", "generated_at")
                            if key in entry and key in reason))
            defaults = shared
            if same:
                defaults = {key: value for key, value in entry.items() if key != "reasons"}
                if "source_topic" in reason or "source_topics" in reason:
                    defaults.pop("source_topic", None)
                    defaults.pop("source_topics", None)
            result.append({**defaults, **reason, "relation": relation})
        return result
    return [{**entry, "relation": _normalize_relation(
        entry.get("relation") or "alternative")}]


def _is_explained(entry):
    return bool(entry.get("model") and entry["model"] != "none:embedding")


def _reverse_reason(forward):
    reverse = forward.get("reverse")
    if reverse is not None:
        if (not isinstance(reverse, dict) or not reverse.get("relation")
                or not isinstance(reverse.get("reason"), str) or not reverse["reason"].strip()
                or not isinstance(reverse.get("evidence"), dict)):
            raise ValueError("invalid reverse connection explanation")
        return {**_provenance(forward), **_provenance(reverse),
                "relation": _normalize_relation(reverse["relation"]),
                "reason": reverse["reason"], "evidence": reverse["evidence"],
                "basis": forward.get("basis", ""), "model": forward.get("model", ""),
                "reverse": {key: forward[key] for key in ("relation", "reason", "evidence")}}
    if _is_explained(forward):
        raise ValueError("generated connection requires a reverse explanation")
    return {**forward, "relation": _normalize_relation(
        REVERSE_RELATION.get(forward["relation"], forward["relation"]))}


def _provenance(entry):
    fields = {k: entry[k] for k in ("source", "generated_at") if entry.get(k)}
    topics = source_topics(entry)
    if topics:
        fields["source_topics"] = sorted(topics)
    return fields


def _with_topics(entry, topics):
    """Keep the legacy primary topic while retaining every retrieval origin."""
    out = dict(entry)
    if topics:
        out["source_topic"] = entry.get("source_topic") if entry.get("source_topic") in topics else min(topics)
    if len(topics) > 1:
        out["source_topics"] = sorted(topics)
    else:
        out.pop("source_topics", None)
    return out


def merge_topic_hits(bucket, links, topic):
    """Union topic hits in retrieval order without choosing new neighbours."""
    positions = {edge["slug"]: i for i, edge in enumerate(bucket)}
    for link in links:
        position = positions.get(link["slug"])
        if position is None:
            positions[link["slug"]] = len(bucket)
            bucket.append(_with_topics(link, source_topics(link) | {topic}))
        else:
            old = bucket[position]
            bucket[position] = _with_topics(old, source_topics(old) | source_topics(link) | {topic})


def _title_part(slug):
    """Slug minus its NNN_ sequence prefix — the part that is stable across
    renumbering. '1762_WoCoCo_Learning...' -> 'WoCoCo_Learning...'. No
    underscore -> returned as-is."""
    return slug.split("_", 1)[1] if "_" in slug else slug


def load_index_slugs():
    """Current valid slugs from _papers_index.json (empty set on any error)."""
    path = os.path.join(PAPERS_DIR, "_papers_index.json")
    try:
        with open(path, "r", encoding="utf-8") as f:
            return {p["slug"] for p in json.load(f) if p.get("slug")}
    except Exception:
        return set()


def build_slug_resolver(index_slugs):
    """Map a (possibly stale) connection slug to the CURRENT index slug.

    Papers keep their title but get re-assigned NNN sequence numbers over time, so
    a connection stored as '1762_WoCoCo_…' becomes an orphan once that paper is
    '1759_WoCoCo_…'. This remaps such an orphan to the current slug by its stable
    title-part, and drops slugs that no longer resolve — deleted (no title match)
    or ambiguous (title-part shared by 2+ current papers, can't safely pick).

    Returns a ``resolve(slug) -> slug | None`` callable carrying ``.stats`` =
    ``{'remapped': {old: new}, 'pruned': set()}``. With an EMPTY index the resolver
    is an identity that never prunes — a safety guard so a failed index load can't
    wipe the connection view.
    """
    index_slugs = set(index_slugs or ())
    stats = {"remapped": {}, "pruned": set()}
    if not index_slugs:
        def _ident(slug):
            return slug
        _ident.stats = stats
        return _ident

    by_tp = {}
    for s in index_slugs:
        by_tp.setdefault(_title_part(s), []).append(s)

    def resolve(slug):
        if not slug:
            return None
        if slug in index_slugs:
            return slug                      # already current
        cands = by_tp.get(_title_part(slug))
        if cands and len(cands) == 1:
            stats["remapped"][slug] = cands[0]
            return cands[0]                  # renumbered -> current slug
        stats["pruned"].add(slug)
        return None                          # deleted or ambiguous -> drop
    resolve.stats = stats
    return resolve


def make_bidirectional_deduped(conns_by_slug, resolve=None):
    """Return a bidirectional, per-target-deduped connections dict.

    For every directed edge A→B we use its separately generated B→A explanation.
    Only legacy neutral entries use :data:`REVERSE_RELATION`. For each ordered pair we keep **one
    reason per relation** — so a paper connected several times under the *same*
    relation (e.g. a forward "foundation" edge plus a reverse "application" edge
    that flips back to "foundation") shows a single "기반 연구" line, while genuinely
    distinct relations (foundation + alternative) each get their own. Forward
    reasons (written from this paper's own perspective) win over reverse-derived
    ones. The top-level ``relation``/``reason`` mirror the highest-priority reason
    for consumers that read a single relation.
    """
    # buckets[src][tgt] = {relation: (payload, is_forward)} — one reason / relation
    buckets = {}

    def _add(src, tgt, payload, is_forward):
        if not src or not tgt or src == tgt:
            return
        rel = _normalize_relation(payload["relation"])
        payload = _provenance(payload) | {key: payload.get(key, "") for key in
                   ("relation", "reason", "basis", "model", "evidence")} | (
                       {"reverse": payload["reverse"]} if "reverse" in payload else {})
        payload["relation"] = rel
        relmap = buckets.setdefault(src, OrderedDict()).setdefault(tgt, OrderedDict())
        explained = _is_explained(payload)
        if explained:
            # A refreshed pair must not retain an incoming legacy cosine reason,
            # even when it used a different relation or has a forward advantage.
            for old_rel, (old, _) in list(relmap.items()):
                if not _is_explained(old):
                    del relmap[old_rel]
        elif any(_is_explained(old) for old, _ in relmap.values()):
            return
        cur = relmap.get(rel)
        if cur:
            topics = source_topics(payload) | source_topics(cur[0])
            if topics:
                payload["source_topics"] = cur[0]["source_topics"] = sorted(topics)
        # A source-perspective reason wins over a synthesized reverse.
        if cur is None or (is_forward and not cur[1]):
            relmap[rel] = (payload, is_forward)

    processed = set()   # sources that were processed, even with no neighbour
    for src, conns in conns_by_slug.items():
        if resolve is not None:
            src = resolve(src)
            if src is None:                  # source paper deleted/ambiguous → drop its edges
                continue
        processed.add(src)
        for entry in conns or []:
            tgt = entry.get("slug")
            if resolve is not None:
                tgt = resolve(tgt)
                if tgt is None:              # target deleted/ambiguous → drop this edge
                    continue
            for forward in _entry_reasons(entry):
                _add(src, tgt, forward, True)
                _add(tgt, src, _reverse_reason(forward), False)

    result = {}
    for src, tgts in buckets.items():
        items = []
        for tgt, relmap in tgts.items():
            reasons = [dict(rr[0]) for rr in relmap.values()]
            reasons.sort(key=lambda r: REL_ORDER.get(r["relation"], 9))
            primary = reasons[0]
            items.append({"slug": tgt, **primary, "reasons": reasons})
        items.sort(key=lambda c: (REL_ORDER.get(c["relation"], 9), c["slug"]))
        result[src] = items
    # A processed paper with no neighbour keeps an explicit empty list:
    # "processed, nothing related" is not the same as "never run".
    for src in processed:
        result.setdefault(src, [])
    return result


def load_global_connections():
    """Load the global store, keeping only embedding-space edges.

    Returns an empty dict if the file is missing.
    """
    if not os.path.exists(GLOBAL_CONN_PATH):
        return {}
    with open(GLOBAL_CONN_PATH, "r", encoding="utf-8") as f:
        stored = json.load(f)
    from lib.related import EMBEDDING_BASIS
    return {slug: [c for c in conns if c.get("basis") == EMBEDDING_BASIS]
            for slug, conns in stored.items()}


def save_global_connections(connections):
    """Replace the global store without exposing a partially written JSON file."""
    atomic_write_json(GLOBAL_CONN_PATH, connections)


def merge_to_global(new_connections, source_topic=None):
    """Merge new connections into global file. Returns merged global connections.

    For each slug, new connections are added alongside existing ones (dedup by target slug).
    A generated explanation replaces an older copy of the same target, so a
    previous topic's neutral entry cannot prevent upgrading the explanation.
    If source_topic is given, existing connections from the SAME topic are replaced
    (prevents stale entries from prior runs of the same topic).
    """
    global_conns = load_global_connections()

    if source_topic:
        # Remove prior connections from this topic for slugs being updated
        for slug in new_connections:
            if slug in global_conns:
                retained = []
                for edge in global_conns[slug]:
                    topics = source_topics(edge)
                    if source_topic not in topics:
                        retained.append(edge)
                    elif topics - {source_topic}:
                        retained.append(_with_topics(edge, topics - {source_topic}))
                global_conns[slug] = retained

    # Merge new connections
    for slug, conns in new_connections.items():
        existing = global_conns.get(slug, [])
        positions = {c["slug"]: i for i, c in enumerate(existing)}
        for c in conns:
            entry = dict(c)
            if source_topic:
                entry["source_topic"] = source_topic
            if c["slug"] not in positions:
                positions[c["slug"]] = len(existing)
                existing.append(entry)
            else:
                position = positions[c["slug"]]
                old = existing[position]
                existing[position] = _with_topics(
                    entry if _is_explained(c) else old, source_topics(old) | source_topics(entry))
        global_conns[slug] = existing

    save_global_connections(global_conns)
    return global_conns


def filter_for_topic(global_conns, topic_slugs):
    """Filter global connections to those where source is in topic_slugs.

    Returns connections dict suitable for topic's _paper_connections.json.
    Connections to targets outside the topic are kept (generate_network filters them).
    """
    topic_set = set(topic_slugs)
    filtered = {}
    for slug, conns in global_conns.items():
        if slug in topic_set:
            # Strip source_topic from output (internal field)
            filtered[slug] = [
                {k: v for k, v in c.items() if k != "source_topic"}
                for c in conns
            ]
    return filtered


def sync_topic_connections(new_connections, topic, topic_slugs, topic_dir, log=print):
    """Full workflow: merge to global → filter for topic → save topic file,
    then re-derive every other topic's view from the same global store.

    Args:
        new_connections: newly computed connections dict {slug: [{slug, relation, reason}]}
        topic: topic name (e.g. "ai4s", "scisci")
        topic_slugs: list of slugs belonging to this topic
        topic_dir: path to topic directory (e.g. docs/ai4s/)
        log: logging function
    """
    # Merge into global (raw directional store)
    global_conns = merge_to_global(new_connections, source_topic=topic)
    global_total = sum(len(v) for v in global_conns.values())
    log(f"  Global connections: {len(global_conns)} papers, {global_total} total links")

    # Derive the bidirectional + per-target-deduped view, then filter for topic.
    # Self-heal renumbered connection endpoints to current slugs (and prune
    # deleted/ambiguous ones) so the consumer view never shows orphan slug-titles.
    _resolve = build_slug_resolver(load_index_slugs())
    bidi_conns = make_bidirectional_deduped(global_conns, resolve=_resolve)
    _st = _resolve.stats
    if _st["remapped"] or _st["pruned"]:
        log(f"  Connections normalized: {len(_st['remapped'])} remapped (renumbered), "
            f"{len(_st['pruned'])} pruned (deleted/ambiguous)")
    topic_conns = filter_for_topic(bidi_conns, topic_slugs)
    topic_total = sum(len(v) for v in topic_conns.values())

    # Save topic file
    conn_path = os.path.join(topic_dir, "_paper_connections.json")
    with open(conn_path, "w", encoding="utf-8") as f:
        json.dump(topic_conns, f, ensure_ascii=False, indent=2)
    log(f"  Topic connections: {len(topic_conns)} papers, {topic_total} links → {conn_path}")

    _resync_other_topic_views(global_conns, topic)
    return topic_conns


def _resync_other_topic_views(global_conns, topic):
    """Re-derive the other topics' views so no two views disagree on a pair.

    Topics share papers, so a run of one topic changes connections that other
    topics also show. Left as they were, two views carry different copies of the
    same claim and ``sync_paper_connections --import`` refuses the whole import.
    ``_cross`` is merged from these views later by ``build_cross_index``.
    """
    from rebuild_connections import (authoritative_view, discover_topics, load_index,
                                      rebuild_data, topic_path)
    index = load_index()
    others = [t for t in discover_topics(index)
              if t not in (topic, "_cross")
              and (topic_path(t) / "_paper_connections.json").exists()]
    if others:
        rebuild_data(others, index=index, global_connections=global_conns,
                     previous_sources=set(),
                     connections=authoritative_view(global_conns, index))
