"""Keep independent relation assertions, including claims withheld from answers."""
from __future__ import annotations

import json
from collections import Counter, defaultdict
import unicodedata

from pipeline.lib.connection_evidence import direction_status, evidence_source, source_topics
if __package__:
    from . import recover_evidence
else:
    import recover_evidence


def _slug(value):
    return unicodedata.normalize("NFC", value).strip()


def _dict(value):
    return value if isinstance(value, dict) else {}


def project(rows, papers, records, edges, findings, *, folder=None):
    by_pair = defaultdict(set)
    dates = {}

    def date(slug, status):
        if (slug, status) not in dates:
            source = recover_evidence.local_source(folder, slug, papers[slug])
            parser = (recover_evidence.posting if status == "preprint_uncertain"
                      else recover_evidence.publication_month)
            dates[slug, status] = parser(source, records[slug])
        return dates[slug, status]
    for row in rows:
        src, dst = _slug(row["slug"]), _slug(row["related_slug"])
        if src in papers and dst in papers and src != dst:
            by_pair[src, dst].add(row["relation"])
    counts = Counter()
    for row in rows:
        src, dst = _slug(row["slug"]), _slug(row["related_slug"])
        label = row["relation"]
        if (src, dst) not in by_pair:
            findings.append(dict(issue="unresolved_relation_endpoint", slug=src, target=dst))
            continue
        try:
            raw = _dict(json.loads(row.get("evidence") or "{}"))
        except (ValueError, TypeError):
            raw = {}
            findings.append(dict(issue="invalid_relation_evidence", slug=src, target=dst))
        reason = _dict(raw.get("reason"))
        provenance = _dict(raw.get("provenance"))
        primary = _dict(raw.get("item"))
        if (primary.get("relation") != label or primary.get("reason") != row["reason"]
                or primary.get("model") != (reason.get("model") or row.get("model"))):
            primary = {}
        evidence = _dict(reason.get("evidence")) or _dict(primary.get("evidence"))
        origin = provenance.get("source") or evidence_source(evidence, reason, primary, row.get("model"))
        origins = provenance.get("source_topics") or sorted(source_topics(reason) or source_topics(primary))
        reverse = by_pair.get((dst, src), set()).copy()
        opposite = _dict(reason.get("reverse") or primary.get("reverse")).get("relation")
        if opposite:
            reverse.add(opposite)
        status = "neutral"
        if label in {"foundation", "extension", "application"}:
            results = {direction_status(label, other, records[src], records[dst])
                       for other in reverse or {None}}
            # Parallel assertions can disagree even when B → A was never deposited.
            forward = by_pair[src, dst]
            if "foundation" in forward and forward.intersection({"extension", "application"}):
                results.add("conflicting_directions")
            prior = provenance.get("direction_status")
            if prior in ("conflicting_directions", "chronology_conflict"):
                results.add(prior)
            status = next((value for value in ("conflicting_directions", "chronology_conflict",
                          "preprint_uncertain", "date_uncertain") if value in results), "supported")
        proof = None
        if (folder and status in {"preprint_uncertain", "date_uncertain"}
                and all(papers[s].get("doi_status") != "conflict" for s in (src, dst))):
            # Only compare postings to postings. No chronology correction may
            # override an opposite assertion or an established date conflict.
            left, right = date(src, status), date(dst, status)
            posting = status == "preprint_uncertain"
            if (posting and left and right) or (not posting and (left or right)):
                field = "preprint_date" if posting else "publication_date"
                a, b = dict(records[src]), dict(records[dst])
                if left:
                    a[field] = left["date"]
                if right:
                    b[field] = right["date"]
                if all(direction_status(label, opposite, a, b) == "supported"
                       for opposite in reverse or {None}):
                    def date_source(r):
                        key = "publication_date" if r.get("publication_date") else "date"
                        return dict(field=key, date=r[key])

                    proof = dict(previous=status, field=field, source=left or date_source(a),
                                 target=right or date_source(b))
                    status = "supported"
        counts[status] += 1
        link = dict(source="paper:" + src, target="paper:" + dst, relation="related_paper",
                    relation_label=label, reason=row["reason"], direction_status=status,
                    provenance=[row["source"]] if row["source"] else [],
                    topics=[t.strip() for t in (row.get("topics") or "").split(",") if t.strip()],
                    model=row.get("model") or reason.get("model"),
                    generated_at=(provenance.get("generated_at") or evidence.get("generated_at")
                                  or reason.get("generated_at") or primary.get("generated_at")),
                    imported_at=provenance.get("imported_at") if provenance else row.get("generated_at"),
                    evidence=evidence, basis=reason.get("basis"), source_topics=origins, evidence_source=origin)
        if proof:
            link["direction_evidence"] = proof
        if status not in {"neutral", "supported"}:
            findings.append(dict(issue="direction_held", slug=src, target=dst, label=label, reason=status))
        edges[link["source"], link["target"], "related_paper", label] = link
    return dict(counts)


def for_answer(link):
    """Raw, contradictory labels and explanations remain accessible in the archive only."""
    if link.get("direction_status") in {None, "supported", "neutral"}:
        return link
    return {**link, "relation_label": "방향 판단 보류", "reason": ""}
