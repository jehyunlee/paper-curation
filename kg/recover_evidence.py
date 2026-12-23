"""Offline, read-only triage for DOI conflicts, bylines, affiliations and chronology.

python -B -m kg.recover_evidence
python -B -m kg.recover_evidence --report .cache/kg-maintenance/recovery.json

The private report groups related pending assertions into review cases. Its
pending_indexes are zero-based. No case changes the registry or bibliography.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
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
    """Never use a disputed paper to validate a byline or publication date."""
    if not paper or paper.get("doi_status") == "conflict":
        return None
    return _matched_source(folder, slug, paper)


def _matched_source(folder, slug, paper):
    """Require agreement between the catalog, original extraction and sidecar.

    Neither an author list nor a DOI in a sidecar independently proves identity.
    """
    if (not folder or not paper or not slug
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

# Order reflects verification dependencies. Identity comes before byline
# and relationship checks. Group repeated assertions under a single decision.
_GUIDE = {
    "recheck_paper_identity": "색인 제목·본문 해시·서지 파일을 재대조한 후 원문 DOI를 확인하세요.",
    "check_repository_version": "Zenodo의 전체 버전 DOI와 개별 버전 DOI를 대조하고 인용한 버전을 확인하세요.",
    "check_multiple_identifiers": "원문 첫 페이지에서 해당 논문 DOI와 다른 논문·자료의 DOI를 구분하세요.",
    "verify_paper_identifiers": "양쪽 논문의 색인 ID와 DB의 연결 대상을 대조하세요.",
    "check_original_byline": "원문 저자란과 DB의 저자 순번을 대조하세요. 순번만으로 소속을 다른 저자에게 옮기지 마세요.",
    "inspect_relation_deposit": "연결 근거의 원본 레코드를 확인하세요.",
    "inspect_bidirectional_claims": "두 논문 간 방향 주장을 모두 검토하세요. 날짜만으로 한쪽을 채택할 수 없습니다.",
    "inspect_claim_and_chronology": "관계 설명의 선후 주장과 두 논문의 공개 시점이 일치하는지 확인하세요.",
    "verify_both_first_posting_dates": "두 논문 모두 최초 공개일을 확인하세요. 프리프린트와 출판일을 섞지 마세요.",
    "verify_publication_dates": "두 논문의 발행일 범위가 겹치면 더 정밀한 발행일이 필요합니다.",
    "verify_author_institution_deposit": "해당 논문의 저자 ID와 소속 표식을 대조하세요. 동명이인과 약어를 확인하세요.",
}


def _doi_conflicts(graph, index):
    """Report competing identifiers without granting them verified status."""
    from pipeline.lib.doi import clean_doi
    from pipeline.lib.doi_status import _header_dois

    slugs = {n["slug"] for n in graph["nodes"] if n["kind"] == "paper" and n.get("doi_status") == "conflict"}
    if not slugs:
        return
    papers = defaultdict(list)
    if index:
        for row in json.loads(index.read_bytes()):
            if isinstance(row, dict) and row.get("slug"):
                slug = unicodedata.normalize("NFC", str(row["slug"])).strip()
                if slug in slugs:
                    papers[slug].append(row)
    for slug in sorted(slugs):
        item = dict(issue="doi_conflict", slug=slug, action="recheck_paper_identity")
        records = papers[slug]
        if len(records) == 1 and records[0].get("doi_status") == "conflict":
            source = _matched_source(index.parent, slug, records[0])
            if source:
                catalog = clean_doi(str(source["catalog_doi"] or "")).casefold()
                deposit = clean_doi(str(source["zotero"].get("DOI") or "")).casefold()
                front = source["header"]
                found = _header_dois(front[:2500].rpartition("\n")[0] if len(front) > 2500 else front)
                item.update(catalog_doi=catalog, sidecar_doi=deposit, header_dois=sorted(found),
                            text_sha256=source["sha256"])
                if catalog and found and found != {catalog}:
                    item["action"] = "check_multiple_identifiers"
                    if found == {deposit} and all(re.fullmatch(r"10\.5281/zenodo\.\d+", doi)
                                                  for doi in (catalog, deposit)):
                        item["action"] = "check_repository_version"
        yield item


def _review_queue(pending):
    groups = defaultdict(list)
    for i, item in enumerate(pending):
        papers = {item["slug"]}
        if item.get("target"):
            papers.add(item["target"])
        groups[item["action"], tuple(sorted(papers))].append(i)
    priority = {action: i for i, action in enumerate(_GUIDE)}
    ordered = sorted(groups, key=lambda key: (priority[key[0]], -len(groups[key]), key[1]))
    return [dict(action=action, papers=list(papers), pending_indexes=groups[action, papers])
            for action, papers in ordered]


def triage(graph, findings, integrity_errors, *, index=None):
    """Count assertions, not distinct authors, papers or pairs."""
    confirmed, pending = [], list(_doi_conflicts(graph, index))
    positions = {}
    for edge in graph["edges"]:
        if edge["relation"] == "authored":
            positions[edge["source"].removeprefix("paper:"), edge.get("author_order")] = edge["target"]
        elif edge["relation"] == "author_affiliated_with":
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
        item = dict(action=action, **{k: v for k, v in finding.items() if k not in {"index", "db"}})
        if issue in {"affiliation_held", "affiliation_order_mismatch", "ambiguous_affiliation"}:
            item["author_at_position"] = positions.get((item["slug"], item["position"]))
            item["affiliation_status"] = "kept_by_id" if issue == "affiliation_order_mismatch" else "held"
        pending.append(item)
    for items in (confirmed, pending):
        items.sort(key=lambda item: (item["slug"], item["issue"], json.dumps(item, sort_keys=True)))
    after = Counter(item["issue"] for item in pending)
    resolved = Counter(item["issue"] for item in confirmed)
    queue = _review_queue(pending)
    summary = dict(papers=sum(n["kind"] == "paper" for n in graph["nodes"]),
                   integrity_errors=integrity_errors, warnings=len(graph["metadata"]["warnings"]),
                   before=dict(after + resolved), confirmed=dict(resolved), remaining=dict(after),
                   confirmed_order_papers=len({i["slug"] for i in confirmed
                                              if i["issue"] == "affiliation_order_mismatch"}),
                   confirmed_direction=dict(Counter(i["proof"]["previous"] for i in confirmed
                                                    if i["issue"] == "direction_held")),
                   actions=dict(Counter(i["action"] for i in pending)),
                   review_cases=len(queue), cases_by_action=dict(Counter(case["action"] for case in queue)))
    return dict(report_type="paper-curation-kg-recovery", schema_version=1,
                summary=summary, confirmed=confirmed, pending=pending, review_queue=queue,
                guide={k: v for k, v in _GUIDE.items() if k in summary["actions"]})


def main(argv=None):
    if __package__:
        from . import audit
    else:
        import audit
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--index", type=Path, default=audit.builder.INDEX)
    parser.add_argument("--db", type=Path, default=audit.builder.DB)
    parser.add_argument("--report", type=Path, help="New private JSON report outside served directories")
    parser.add_argument("--strict", action="store_true", help="Also fail when any review case remains")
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
        report = triage(graph, findings, len(findings) - before, index=args.index)
        if dest:
            audit.write_report(dest, report)
    except (OSError, ValueError, KeyError, TypeError, sqlite3.Error) as exc:
        print(json.dumps({"error": "recovery_failed", "type": type(exc).__name__}))
        return 2
    print(json.dumps(report["summary"], sort_keys=True))
    return int(bool(report["summary"]["integrity_errors"] or report["summary"]["warnings"]
                    or args.strict and report["pending"]))


if __name__ == "__main__":
    raise SystemExit(main())
