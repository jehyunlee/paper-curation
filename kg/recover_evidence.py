"""Offline, read-only triage for author order and relation chronology.

python -B -m kg.recover_evidence
python -B -m kg.recover_evidence --report .cache/kg-maintenance/recovery.json
"""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime
import hashlib
import io
import json
from pathlib import Path
import re
import sqlite3
import unicodedata


def _title(label):
    return " ".join(re.findall(r"[^\W_]+", unicodedata.normalize("NFKC", label).casefold()))


def local_source(folder, slug, paper):
    """Require agreement between the catalog, original extraction and sidecar.

    Neither an author list nor a DOI in a sidecar independently proves identity.
    """
    if (not folder or not paper or paper.get("doi_status") == "conflict" or not slug
            or Path(slug).name != slug or slug.startswith((".", "_"))):
        return None
    base = Path(folder) / slug
    sidecar, text = base / "bibliography.json", base / "text.md"
    if any(path.is_symlink() for path in (Path(folder), base, sidecar, text)):
        return None
    try:
        if not text.is_file() or not sidecar.is_file() or sidecar.stat().st_size > 8_000_000:
            return None
        raw = json.loads(sidecar.read_bytes())
        if not isinstance(raw, dict) or raw.get("schema") != "bibliography-sidecar-1":
            return None
        z = raw.get("zotero")
        title = _title(paper.get("title", ""))
        prefix = paper.get("text_md_sha256")
        if (not title or not isinstance(z, dict) or _title(z.get("title", "")) != title
                or not isinstance(prefix, str) or len(prefix) not in {16, 64}
                or paper.get("zotero_item_key") and z.get("key") != paper["zotero_item_key"]):
            return None
        with text.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
            if digest != raw.get("text_md_sha256") or not digest.startswith(prefix):
                return None
            stream.seek(0)
            with io.TextIOWrapper(stream, encoding="utf-8-sig") as reader:
                front = reader.read(3500)
        if " " + title + " " not in " " + _title(front) + " ":
            return None
        return dict(header=front, title=title, zotero=z, authors=raw.get("authors"), sha256=digest,
                    catalog_doi=paper.get("doi"))
    except (OSError, ValueError, TypeError, RecursionError):
        return None


def posting(source, record):
    """Use an explicit arXiv v1 date only, never the date of an update."""
    if not source:
        return None
    z = source["zotero"]
    ids = re.findall(r"(?i)\barxiv:\s*(\d{4}\.\d{4,5})v(\d+)\b", source["header"])
    v1 = re.search(r"(?im)^[ \t#]*arxiv:\s*(\d{4}\.\d{4,5})v1\s*\[[^\]\n]+\]\s*"
                   r"(\d{1,2})\s*([A-Za-z]{3})\s*(\d{4})\s*$", source["header"])
    arxiv = record.get("arxiv_id")
    if v1 and ids == [(v1[1], "1")]:
        archive = z.get("archiveID")
        if ((arxiv and arxiv != v1[1])
                or (archive and archive not in (v1[1], "arXiv:" + v1[1]))):
            return None
        for value in (source.get("catalog_doi"), record.get("doi"), record.get("DOI"),
                      z.get("DOI"), z.get("doi")):
            _, prefix, identifier = str(value or "").strip().casefold().partition("10.48550/arxiv.")
            if prefix and identifier not in (v1[1], v1[1] + "v1"):
                return None
        try:
            stamp = datetime.strptime(f"{v1[2]} {v1[3]} {v1[4]}", "%d %b %Y")
        except ValueError:
            return None
        day = stamp.date().isoformat()
        if (stamp.strftime("%y%m") != v1[1][:4] or record.get("preprint_date") not in (None, "", day)
                or record.get("document_type") == "preprint" and record.get("publication_date") != day):
            return None
        return dict(field="text.md:arXiv-v1", date=day, arxiv_id=v1[1], sha256=source["sha256"])
    return None


def publication_month(source, record):
    """Keep month precision. Never substitute a submission, acceptance or access date."""
    if (not source or source["zotero"].get("itemType") != "journalArticle"
            or record.get("document_type") != "journalArticle"
            or re.search(r"(?i)\barxiv:\s*\d", source["header"])):
        return None
    raw = source["zotero"].get("date")
    if not isinstance(raw, str) or raw != record.get("publication_date"):
        return None
    match = re.fullmatch(r"(0?[1-9]|1[0-2])/((?:19|20)\d{2})", raw)
    if match and re.search(r"\b" + match[2] + r"\b", source["header"]):
        return dict(field="bibliography.json:zotero.date", date=f"{match[2]}-{int(match[1]):02d}",
                    sha256=source["sha256"])
    return None


_ACTIONS = {
    "affiliation_held": "verify_author_institution_deposit",
    "ambiguous_affiliation": "verify_author_institution_deposit",
    "invalid_affiliation_evidence": "verify_author_institution_deposit",
    "affiliation_order_mismatch": "check_original_byline",
    "byline": "check_original_byline",
    "duplicate_author_position": "check_original_byline",
    "unresolved_relation_endpoint": "verify_paper_identifiers",
    "invalid_relation_evidence": "inspect_relation_deposit",
    "direction_held": "verify_publication_dates",
}
_REVIEW_DIRECTION = {
    "conflicting_directions": "inspect_bidirectional_claims",
    "preprint_uncertain": "verify_both_first_posting_dates",
    "chronology_conflict": "inspect_claim_and_chronology",
}


def triage(graph, findings, integrity_errors):
    """Count assertions, not distinct authors, papers or pairs."""
    confirmed, pending = [], []
    for edge in graph["edges"]:
        if edge["relation"] == "author_affiliated_with":
            for slug, ref in edge["papers"].items():
                for proof in ref.get("order_evidence", []):
                    confirmed.append(dict(issue="affiliation_order_mismatch", slug=slug,
                                          author=edge["source"], institution=edge["target"], proof=proof))
        elif edge.get("direction_evidence"):
            confirmed.append(dict(issue="direction_held", slug=edge["source"].removeprefix("paper:"),
                                  target=edge["target"].removeprefix("paper:"), label=edge["relation_label"],
                                  proof=edge["direction_evidence"]))
    for finding in findings:
        issue = finding["issue"]
        if issue not in _ACTIONS or (issue == "byline" and finding.get("choice") != "conflict"):
            continue
        action = _ACTIONS[issue]
        if issue == "direction_held":
            action = _REVIEW_DIRECTION.get(finding.get("reason"), action)
        pending.append(dict(action=action, **{k: v for k, v in finding.items() if k not in {"index", "db"}}))
    for items in (confirmed, pending):
        items.sort(key=lambda item: (item["slug"], item["issue"], json.dumps(item, sort_keys=True)))
    after = Counter(item["issue"] for item in pending)
    resolved = Counter(item["issue"] for item in confirmed)
    summary = dict(papers=sum(n["kind"] == "paper" for n in graph["nodes"]),
                   integrity_errors=integrity_errors, warnings=len(graph["metadata"]["warnings"]),
                   before=dict(after + resolved), confirmed=dict(resolved), remaining=dict(after),
                   confirmed_order_papers=len({i["slug"] for i in confirmed
                                              if i["issue"] == "affiliation_order_mismatch"}),
                   confirmed_direction=dict(Counter(i["proof"]["previous"] for i in confirmed
                                                    if i["issue"] == "direction_held")),
                   actions=dict(Counter(i["action"] for i in pending)))
    return dict(report_type="paper-curation-kg-recovery", schema_version=1,
                summary=summary, confirmed=confirmed, pending=pending)


def main(argv=None):
    if __package__:
        from . import audit
    else:
        import audit
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--index", type=Path, default=audit.builder.INDEX)
    parser.add_argument("--db", type=Path, default=audit.builder.DB)
    parser.add_argument("--report", type=Path, help="New private JSON report outside served directories")
    args = parser.parse_args(argv)
    try:
        if args.report and args.report.exists():
            raise ValueError("Choose a new report path")
        dest = audit.report_path(args.report, args.index, args.db) if args.report else None
    except (OSError, ValueError, RuntimeError):
        print(json.dumps({"error": "unsafe_or_existing_report_path"}))
        return 2
    try:
        if not args.db.is_file():
            raise FileNotFoundError("Missing bibliography")
        findings = []
        graph = audit.builder.build(args.index, args.db, findings=findings)
        before = len(findings)
        audit.check_graph(graph, args.db, findings)
        report = triage(graph, findings, len(findings) - before)
        if dest:
            audit.write_report(dest, report)
    except (OSError, ValueError, KeyError, TypeError, sqlite3.Error) as exc:
        print(json.dumps({"error": "recovery_failed", "type": type(exc).__name__}))
        return 2
    print(json.dumps(report["summary"], sort_keys=True))
    return int(bool(report["summary"]["integrity_errors"] or report["summary"]["warnings"]))


if __name__ == "__main__":
    raise SystemExit(main())
