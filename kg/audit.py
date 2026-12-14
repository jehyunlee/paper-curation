#!/usr/bin/env python3
"""Audit a fresh in-memory KG without updating graph.json or browser views.

    python kg/audit.py
    python kg/audit.py --strict --report .cache/kg-audit.json

Only aggregate counts go to stdout. The optional report contains private
paper identifiers, author names and evidence details. Run between DB updates.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from contextlib import closing
import json
from pathlib import Path
import re
import sqlite3
import tempfile
import unicodedata

if __package__:
    from . import build_knowledge_graph as builder
else:
    import build_knowledge_graph as builder


def _expected_affiliations(db, authorships, findings):
    """Check the exact deposit per retained byline, independent of graph joins."""
    expected = defaultdict(set)
    # An ID can occupy different slots in different sources. Only the
    # explicitly quarantined slot is exempt from the completeness check.
    held = {(f["slug"], aid, f.get("position")) for f in findings
            if f["issue"] in {"affiliation_held", "ambiguous_affiliation"}
            for aid in f.get("author_ids", [f.get("author_id")])}
    if db.is_file():
        with closing(sqlite3.connect(db.resolve().as_uri() + "?mode=ro", uri=True)) as conn:
            fields = {r[1] for r in conn.execute("PRAGMA table_info(paper_author_institutions)")}
            order = "a.author_order" if "author_order" in fields else "NULL"
            for slug, author, institution, source, position in conn.execute(f"""
                SELECT p.slug, a.author_id, a.institution_id, a.source, {order}
                FROM paper_author_institutions a JOIN papers p USING (paper_id)
            """):
                slug, aid = builder.text(slug), f"author:db:{author}"
                if ((slug, aid) in authorships and source not in builder.GUESSED_AFFILIATIONS
                        and (slug, author, position) not in held):
                    expected[slug, aid, f"institution:{institution}"].add(source)
    return expected


def _sources(values):
    if not isinstance(values, list) or not all(isinstance(v, str) and v.strip() for v in values):
        return set()
    return set(values)


def _check_relations(graph, db, papers, findings):
    """Compare each assertion, not just the number of connected paper pairs."""
    if not db.is_file():
        return
    expected = Counter()
    with closing(sqlite3.connect(db.resolve().as_uri() + "?mode=ro", uri=True)) as conn:
        for src, dst, label, reason in conn.execute("""
            SELECT p.slug, q.slug, c.relation, c.reason FROM paper_connections c
            JOIN papers p ON p.paper_id=c.paper_id
            JOIN papers q ON q.paper_id=c.related_paper_id
        """):
            src, dst = builder.text(src), builder.text(dst)
            if src in papers and dst in papers and src != dst:
                expected[src, dst, label, reason] += 1
    actual = Counter((e["source"].removeprefix("paper:"), e["target"].removeprefix("paper:"),
                      e.get("relation_label"), e.get("reason"))
                     for e in graph["edges"] if e["relation"] == "related_paper")
    for issue, diff in (("missing_relation", expected - actual), ("unexpected_relation", actual - expected)):
        for (src, dst, label, _), count in diff.items():
            findings.append(dict(issue=issue, slug=src, target=dst, label=label, count=count))


def check_graph(graph, db, findings):
    papers = {n["slug"]: n for n in graph["nodes"] if n["kind"] == "paper"}
    _check_relations(graph, db, papers, findings)
    slugs = {n["id"]: slug for slug, n in papers.items()}
    authorships, positions, institutions = set(), set(), {}
    affiliations = []
    for link in graph["edges"]:
        slug = slugs.get(link["source"], "")
        target = link["target"]
        if link["relation"] == "authored":
            position = link.get("author_order")
            if not slug or type(position) is not int or position < 1:
                findings.append({"slug": slug, "issue": "invalid_author_order", "author": target})
            elif (slug, position) in positions:
                findings.append({"slug": slug, "issue": "duplicate_author_order", "position": position})
            else:
                positions.add((slug, position))
            authorships.add((slug, target))
        elif link["relation"] == "affiliated_with":
            institutions[slug, target] = _sources(link.get("provenance"))
        elif link["relation"] == "author_affiliated_with":
            affiliations.append(link)

    expected = _expected_affiliations(db, authorships, findings)
    supported = set()
    for link in affiliations:
        aid, iid = link["source"], link["target"]
        refs = link.get("papers")
        pair = {"author": aid, "institution": iid}
        if not isinstance(refs, dict) or not refs:
            findings.append({"issue": "missing_affiliation_evidence", "slug": "", **pair})
            continue
        provenance = set()
        for slug, ref in refs.items():
            deposit = expected.pop((slug, aid, iid), set())
            sources = _sources(ref.get("sources")) if isinstance(ref, dict) else set()
            provenance.update(sources)
            if slug not in papers:
                reason = "unknown_paper"
            elif (slug, aid) not in authorships:
                reason = "missing_authorship"
            elif (slug, iid) not in institutions:
                reason = "missing_paper_institution"
            elif not isinstance(ref, dict) or "date" not in ref or ref["date"] != papers[slug].get("date", ""):
                reason = "date_mismatch"
            elif not sources or sources != deposit or not sources <= institutions[slug, iid]:
                reason = "source_mismatch"
            else:
                supported.add(slug)
                continue
            findings.append({"issue": "invalid_affiliation_evidence", "slug": slug, "reason": reason, **pair})
        if provenance != _sources(link.get("provenance")):
            findings.append({"issue": "affiliation_provenance_mismatch", "slug": "", **pair})
    for slug, aid, iid in expected:
        findings.append({"issue": "omitted_affiliation_evidence", "slug": slug,
                         "author": aid, "institution": iid})
    return len(affiliations), len(supported)


def audit(index=builder.INDEX, db=builder.DB):
    rows = json.loads(index.read_text(encoding="utf-8"))
    if not isinstance(rows, list):
        raise ValueError("Expected an index array")
    findings = []
    graph = builder.build(index, db, findings=findings)
    # A byline independently confirmed by the paper header is informational.
    unresolved = sum(f.get("decision") != "count_once" and not (f["issue"] == "byline" and f.get("choice") in {"db", "index"})
                     for f in findings)
    # Free-form metadata is private and must not become a stdout counter key.
    for item in findings:
        if "reason" in item and not re.fullmatch(
                r"(?:conflicting_directions|date_uncertain|preprint_uncertain|chronology_conflict|first_author_mismatch|author_mismatch_at_\d+)(?:_confirmed_by_header)?"
                r"|unresolved|sidecar_title_mismatch|missing_byline|inconsistent_byline",
                str(item["reason"])):
            item["reason"] = "other"

    before = len(findings)
    slugs = set()
    for i, row in enumerate(rows):
        slug = builder.text(row.get("slug")) if isinstance(row, dict) else ""
        if not slug:
            findings.append({"slug": "", "issue": "missing_index_slug", "row": i})
        elif slug in slugs:
            findings.append({"slug": slug, "issue": "duplicate_index_slug", "row": i})
        else:
            slugs.add(slug)
    output = Counter(n["slug"] for n in graph["nodes"] if n["kind"] == "paper")
    for slug in sorted(slugs | output.keys()):
        if output[slug] != int(slug in slugs):
            findings.append({"slug": slug, "issue": "paper_membership_mismatch"})
    affiliations, supported = check_graph(graph, db, findings)
    warnings = graph["metadata"]["warnings"]
    summary = {
        "schema_version": 1, "input_rows": len(rows), "input_papers": len(slugs),
        "relation_status": graph["metadata"]["counts"]["relation_status"],
        "citations": graph["metadata"]["citations"],
        "doi_recovery": graph["metadata"]["doi_recovery"],
        "concepts": graph["metadata"]["concepts"],
        "output_papers": output.total(), "author_affiliations": affiliations,
        "supported_papers": supported, "warnings": len(warnings),
        "integrity_errors": len(findings) - before, "unresolved": unresolved,
        "findings": len(findings), "issues": dict(Counter(f["issue"] for f in findings)),
        "reasons": dict(Counter(f["reason"] for f in findings if f.get("reason"))),
    }
    return {"report_type": "paper-curation-kg-audit", "summary": summary, "warnings": warnings, "findings": findings}


def report_path(path, index, db):
    # Match aliases on case-insensitive and Unicode-normalizing filesystems.
    def key(p):
        return Path(unicodedata.normalize("NFC", str(p)).casefold())

    dest = path.resolve()
    served = {builder.ROOT / name for name in ("docs", "kg", "dist-public")}
    if (path.is_symlink() or dest.name.casefold() == "graph.json"
            or key(dest) in {key(index.resolve()), key(db.resolve())}
            or any(key(path.absolute()).is_relative_to(key(directory))
                   or key(dest).is_relative_to(key(directory.resolve())) for directory in served)):
        raise ValueError("Unsafe report destination")
    if dest.suffix.casefold() != ".json":
        raise ValueError("Report must be JSON")
    if dest.exists():
        previous = json.loads(dest.read_bytes())
        if not (isinstance(previous, dict) and previous.get("report_type") == "paper-curation-kg-audit"):
            raise ValueError("Refusing to overwrite a non-report file")
    return dest


def write_report(path, report):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                     delete_on_close=False) as stream:
        json.dump(report, stream, ensure_ascii=False, indent=2)
        stream.write("\n")
        stream.close()
        Path(stream.name).replace(path)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--index", type=Path, default=builder.INDEX)
    parser.add_argument("--db", type=Path, default=builder.DB)
    parser.add_argument("--report", type=Path, help="Private JSON details, e.g. .cache/kg-audit.json")
    parser.add_argument("--strict", action="store_true",
                        help="Exit 1 for integrity errors, unresolved findings or DB coverage warnings")
    args = parser.parse_args(argv)
    try:
        dest = report_path(args.report, args.index, args.db) if args.report else None
    except (OSError, ValueError, RuntimeError):
        print(json.dumps({"error": "unsafe_report_path", "suggestion": ".cache/kg-audit.json"}))
        return 2
    try:
        report = audit(args.index, args.db)
        if dest:
            write_report(dest, report)
    except (OSError, ValueError, TypeError, KeyError, sqlite3.Error) as exc:
        print(json.dumps({"error": "audit_failed", "type": type(exc).__name__}))
        return 2
    summary = report["summary"]
    print(json.dumps(summary, ensure_ascii=False, sort_keys=True))
    return int(args.strict and any(summary[k] for k in ("integrity_errors", "unresolved", "warnings")))


if __name__ == "__main__":
    raise SystemExit(main())
