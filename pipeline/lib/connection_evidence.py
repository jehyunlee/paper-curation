"""Evidence attached to a retrieved pair, independent of the neighbour rank."""
from __future__ import annotations

import calendar
from datetime import date, datetime
import re


_DIRECTION = {"foundation": -1, "extension": 1, "application": 1}
_DATE = re.compile(r"^(\d{4})(?:[-./](\d{1,2})(?:[-./](\d{1,2}))?)?$")


def _interval(raw):
    """Preserve calendar precision. A year is not January 1st."""
    text = str(raw or "").strip().split("T", 1)[0]
    match = _DATE.fullmatch(text)
    if not match:
        for fmt in ("%m/%d/%Y", "%B %d, %Y", "%b %d, %Y"):
            try:
                exact = datetime.strptime(text, fmt).date()
                return exact, exact
            except ValueError:
                continue
        return None
    year, month, day = (int(v) if v else None for v in match.groups())
    try:
        if month is None:
            return date(year, 1, 1), date(year, 12, 31)
        if day is None:
            return date(year, month, 1), date(year, month, calendar.monthrange(year, month)[1])
        exact = date(year, month, day)
        return exact, exact
    except ValueError:
        return None


def _preprint(paper):
    kind = str(paper.get("document_type") or paper.get("itemType") or "").casefold()
    doi = str(paper.get("doi") or "").casefold()
    return (kind in {"preprint", "posted-content"} or "10.48550/arxiv." in doi
            or bool(not kind and not doi and (paper.get("arxiv_id") or paper.get("arxiv"))))


def direction_status(relation, reverse_relation, source: dict, target: dict) -> str:
    """Test a target-relative claim without inferring citation or influence.

    A positive sign means the target must be later. A preprint and a published
    article describe different stages of the publication cycle. Compare posted
    dates for both when available, never a posting against publication.
    """
    forward = _DIRECTION.get(relation, 0)
    reverse = _DIRECTION.get(reverse_relation, 0)
    if not (forward or reverse):
        return "neutral"
    if forward and forward == reverse:
        return "conflicting_directions"
    first, second = _preprint(source), _preprint(target)

    def when(paper, preprint):
        published = paper.get("publication_date") or paper.get("date")
        if first or second:
            return _interval(paper.get("preprint_date") or (published if preprint else None))
        return _interval(published)

    left, right = when(source, first), when(target, second)
    if not (left and right):
        return "preprint_uncertain" if first != second else "date_uncertain"
    required = forward or -reverse
    if required < 0:
        left, right = right, left
    if left[0] > right[1]:
        return "chronology_conflict"
    if left[1] >= right[0]:
        return "date_uncertain"
    return "supported"


def source_topics(entry):
    """Retrieval topics may differ from topics displaying this connection."""
    values = entry.get("source_topics") or []
    if not isinstance(values, list):
        values = []
    return {v for v in [*values, entry.get("source_topic")] if isinstance(v, str) and v.strip()}


def recover_topics(raw, claims):
    """Backfill origins lost in older topic projections, using exact claims only."""
    def match(src, dst, entry, parent):
        key = (src, dst, entry.get("relation"))
        claim = claims.get(key)
        if (not claim or entry.get("reason") != claim["reason"]
                or (entry.get("model") or parent.get("model") or "none:embedding") != claim["model"]):
            return
        stored = claim["evidence"]["reason"].get("evidence", {})
        original = entry.get("evidence") or {}
        if any(stored.get(field) != original.get(field) for field in ("source_sha256", "target_sha256")):
            return
        claim.setdefault("origins", set()).update(source_topics(parent))

    for src, items in raw.items():
        for item in items:
            if item.get("basis") != "embedding":
                continue
            match(src, item["slug"], item, item)
            if item.get("reverse"):
                match(item["slug"], src, item["reverse"], item)


def contradictory_pairs(claims):
    """Check both the embedded reverse and independently deposited directions."""
    observed = {}
    conflicts = set()
    for (src, dst, relation), claim in claims.items():
        reverse = (claim["evidence"]["reason"].get("reverse") or {}).get("relation")
        for sign in (_DIRECTION.get(relation, 0), -_DIRECTION.get(reverse, 0)):
            if not sign:
                continue
            if observed.get((src, dst), sign) != sign:
                conflicts.update(((src, dst), (dst, src)))
            observed[src, dst], observed[dst, src] = sign, -sign
    return conflicts


def evidence_source(evidence, reason, primary, model):
    """Classify only the matching claim, including older records without explicit provenance."""
    origin = evidence.get("source") or reason.get("source") or primary.get("source")
    if not origin:
        if evidence.get("source_quote") and evidence.get("target_quote"):
            origin = "original_text"
        elif str(evidence.get("prompt_version", "")).startswith("paper-summary-comparison-"):
            origin = "summary"
        elif model == "none:embedding":
            origin = "retrieval"
        else:
            origin = "unknown"
    return origin


def provenance(claim, relation, source, target, imported_at):
    """Describe exactly what supports this claim, independently of sync time."""
    metadata = claim["evidence"]
    header, reason = metadata["item"], metadata["reason"]
    primary = header if (header.get("relation") == relation
                         and header.get("reason") == claim["reason"]
                         and header.get("model") == reason.get("model")) else {}
    evidence = reason.get("evidence") or primary.get("evidence") or {}
    origin = evidence_source(evidence, reason, primary, claim["model"])
    origins = source_topics(reason) or source_topics(primary)
    reverse = (reason.get("reverse") or primary.get("reverse") or {}).get("relation")
    status = direction_status(relation, reverse, source, target)
    return {
        "source": origin,
        "source_topics": sorted(origins | claim.get("origins", set())),
        "generated_at": (evidence.get("generated_at") or reason.get("generated_at")
                         or primary.get("generated_at")),
        "imported_at": imported_at,
        "direction_status": status,
    }
