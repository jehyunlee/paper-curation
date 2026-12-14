"""Project explicit references-v1 DOI links onto verified works in the local corpus."""
from __future__ import annotations

from collections import Counter, defaultdict
from itertools import combinations
from pathlib import Path
import re
import unicodedata

from pipeline.lib.doi import clean_doi


_ENTRY = re.compile(r"^(\d+)\. (.+)$")
_LINK = re.compile(r"^\[(.+)\]\(https://doi\.org/(.+)\)$")


def _doi(value):
    return clean_doi(value).casefold() if isinstance(value, str) else ""


def _title(text):
    if not isinstance(text, str):
        return ""
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


def _read(path):
    """Read only the structured list emitted by pipeline.lib.metrics.store."""
    import yaml

    try:
        raw = path.read_text(encoding="utf-8-sig")
        if not raw.startswith("---\n"):
            raise ValueError
        header, body = raw[4:].split("\n---\n", 1)
        meta = yaml.safe_load(header)
        if not isinstance(meta, dict) or meta.get("schema") != "references-v1" or meta.get("source") != "crossref":
            return None, [], "unsupported_references"
        first = len(header.splitlines()) + 3
        entries = []
        links = 0
        for line, text in enumerate(body.splitlines(), first):
            item = _ENTRY.fullmatch(text)
            if not item:
                continue
            if int(item[1]) != len(entries) + 1:
                raise ValueError
            link = _LINK.fullmatch(item[2])
            if link:
                links += 1
            entries.append((line, link))
        if (type(meta.get("count")) is not int or type(meta.get("with_doi")) is not int
                or meta["count"] != len(entries) or meta["with_doi"] != links):
            raise ValueError
        return meta, entries, ""
    except (OSError, ValueError, yaml.YAMLError, RecursionError):
        return None, [], "invalid_references"


def _identity(paper, record):
    doi = _doi(paper.get("doi"))
    if paper.get("doi_status") == "conflict" or (doi and record.get("doi") and doi != _doi(record["doi"])):
        return "conflict"
    if not doi or paper.get("doi_status") == "missing":
        return "missing"
    if paper.get("doi_status") != "verified" or paper.get("doi_verified") is False:
        return "unverified"
    return ""


def _years(record):
    return [int(match[1]) for field in ("date", "publication_date", "published_online_date", "preprint_date")
            if (match := re.match(r"^(\d{4})(?:$|[-./])", str(record.get(field) or "")))]


def project(folder, papers, records, edges, findings, work_ids):
    """Add a directed edge once per work pair. DB-only DOI hits remain candidates."""
    by_doi = defaultdict(set)
    work = {slug: work_ids.get(slug, "paper:" + slug) for slug in papers}
    status = {}
    for slug, paper in papers.items():
        record = records.get(slug, paper)
        status[slug] = _identity(paper, record)
        for doi in {_doi(paper.get("doi")), _doi(record.get("doi"))} - {""}:
            by_doi[doi].add(slug)
    for slugs in by_doi.values():
        if len({work[slug] for slug in slugs}) > 1:
            for slug in slugs:
                status[slug] = status[slug] or "ambiguous"

    files = references = doi_references = candidates = 0
    issues, reasons, seen = Counter(), Counter(), set()
    for slug in sorted(papers):
        paper = papers[slug]
        path = Path(folder) / slug / "references.md"
        if (Path(slug).name != slug or slug in {"", ".", ".."} or path.parent.is_symlink()
                or path.is_symlink()):
            issues["unsafe_reference_path"] += 1
            findings.append(dict(slug=slug, issue="unsafe_reference_path"))
            continue
        if not path.is_file():
            continue
        files += 1
        meta, entries, problem = _read(path)
        if problem:
            issues[problem] += 1
            findings.append(dict(slug=slug, issue=problem))
            continue
        references += len(entries)
        owner = _doi(meta.get("doi"))
        source_issue = status[slug]
        if (not isinstance(meta.get("slug"), str) or unicodedata.normalize("NFC", meta["slug"]) != slug
                or not _title(meta.get("title")) or _title(meta["title"]) != _title(paper.get("title"))):
            source_issue = "paper_mismatch"
        elif not owner or any(row.get("doi") and owner != _doi(row["doi"])
                              for row in (paper, records.get(slug, {}))):
            source_issue = "doi_mismatch"
        if source_issue:
            issues[source_issue] += 1
            if source_issue in {"paper_mismatch", "doi_mismatch", "conflict"}:
                findings.append(dict(slug=slug, issue="reference_source_" + source_issue))
        for number, (line, link) in enumerate(entries, 1):
            if not link:
                reasons["without_doi"] += 1
                continue
            doi_references += 1
            doi = _doi(link[1])
            if link[1].casefold() != link[2].casefold():
                reasons["doi_link_mismatch"] += 1
                continue
            if not doi or doi != link[1].casefold():
                reasons["unsupported_doi"] += 1
                continue
            targets = by_doi.get(doi)
            if not targets:
                reasons["outside_corpus"] += 1
                continue
            candidates += 1
            if source_issue:
                reasons["source_" + source_issue] += 1
                continue
            if len({work[target] for target in targets}) > 1:
                reasons["target_ambiguous"] += 1
                continue
            target = min(targets)
            pair = work[slug], work[target]
            if pair[0] == pair[1]:
                reasons["same_work"] += 1
                continue
            unresolved = sorted({status[item] for item in targets} - {""})
            if unresolved:
                reasons["target_" + unresolved[0]] += 1
                continue
            years = _years(records.get(slug, paper))
            cited_years = _years(records.get(target, papers[target]))
            if years and cited_years and max(years) < min(cited_years):
                reasons["chronology_conflict"] += 1
                findings.append(dict(slug=slug, target=target, issue="reference_chronology_conflict", line=line))
                continue
            if pair in seen:
                reasons["duplicate"] += 1
                continue
            seen.add(pair)
            src, dst = "paper:" + slug, "paper:" + target
            edges[src, dst, "cites"] = dict(source=src, target=dst, relation="cites",
                provenance=["references.md"], doi=doi, source_doi=owner, line=line,
                reference_number=number, provider="crossref", updated=str(meta.get("updated") or ""))
    excluded = {"without_doi", "outside_corpus", "unsupported_doi", "doi_link_mismatch"}
    return dict(files=files, references=references, doi_references=doi_references,
                internal_candidates=candidates, confirmed=len(seen), held_candidates=candidates - len(seen),
                candidate_reasons={k: n for k, n in reasons.items() if k not in excluded},
                reasons=dict(reasons), file_issues=dict(issues))


def _shared(edges, common, member):
    neighbors = defaultdict(set)
    for edge in edges.values() if isinstance(edges, dict) else edges:
        if edge.get("relation") == "cites" and edge[common] != edge[member]:
            neighbors[edge[common]].add(edge[member])
    pairs = defaultdict(list)
    for witness, members in sorted(neighbors.items()):
        for pair in combinations(sorted(members), 2):
            pairs[pair].append(witness)
    return {pair: tuple(witnesses) for pair, witnesses in pairs.items()}


def co_citation(edges):
    """Pairs of cited papers and the papers that cite both."""
    return _shared(edges, "source", "target")


def bibliographic_coupling(edges):
    """Pairs of citing papers and the references they share."""
    return _shared(edges, "target", "source")
