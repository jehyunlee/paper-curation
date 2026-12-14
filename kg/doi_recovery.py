"""Recheck publisher identifiers inside the original first page, without editing the registry.

Run python -B -m kg.doi_recovery for aggregate coverage. A DB value, sidecar,
review or reference list alone never turns a candidate into a confirmed DOI.
"""
from __future__ import annotations

from collections import Counter, defaultdict
import json
from pathlib import Path
import re
import unicodedata

if __package__:
    from . import recover_evidence
else:
    import recover_evidence

from pipeline.lib.doi import clean_doi
from pipeline.lib.doi_status import _header_dois, _PLACEHOLDER

_IDENTIFIER = re.compile(
    r"^(?:[>|#*\s]*)(?:(?:article\s+)?doi\s*[:：]?\s*)?"
    r"(?:https?://(?:dx\.)?doi\.org/)?(10\.\d{4,9}/[^\s<>|*]+)\s*[|*]*$", re.I)
_STOP = re.compile(r"^(?:#+\s*|\d+[.]?\s+)?(?:references?|bibliography|acknowledg(?:e)?ments?|"
                   r"data availability|works cited|literature cited|참고문헌)\b|^\[\d+\]", re.I)
_UNRELATED = re.compile(r"\b(?:dataset|source code|supplementary|data availability|"
                        r"please (?:also )?cite|code availability|adapted from)\b", re.I)


def _doi(value):
    return clean_doi(str(value or "")).casefold()


def _proof(path, expected):
    with path.open(encoding="utf-8-sig") as stream:
        sample = stream.read(8001)
    if len(sample) > 8000:
        sample = sample[:8000].rpartition("\n")[0]
    head = _header_dois(sample[:2500].rpartition("\n")[0])
    if head and head != {expected}:
        return None
    found = {}
    preceding = ""
    for number, line in enumerate(sample.splitlines()[:150], 1):
        line = line.strip()
        if _STOP.match(line):
            break
        match = _IDENTIFIER.fullmatch(line)
        if match and not _UNRELATED.search(preceding):
            found.setdefault(_doi(match[1]), number)
        if line:
            preceding = line
    if set(found) == {expected}:
        return dict(source="text.md", line=found[expected], basis="publisher_doi")
    return None


def project(folder, papers, database):
    """Only replace immutable paper copies for which all identity checks succeed."""
    stats = Counter()
    candidates = defaultdict(list)
    for item in database:
        slug = unicodedata.normalize("NFC", item["slug"])
        if slug in papers:
            candidates[slug].append(item)
    output = dict(papers)
    for slug, rows in candidates.items():
        p = papers[slug]
        if p.get("doi_status") not in {"unverified", "missing"} or len(rows) != 1:
            continue
        row = rows[0]
        expected = _doi(row.get("doi"))
        if not expected or _PLACEHOLDER.search(expected):
            continue
        stats["candidates"] += 1
        if p.get("doi") and _doi(p["doi"]) != expected:
            stats["disagreement"] += 1
            continue
        source = recover_evidence.local_source(folder, slug, p)
        if not source:
            stats["uncertain_identity"] += 1
            continue
        if (len(source["title"]) < 20 or recover_evidence._title(row.get("title") or "") != source["title"]
                or _doi(source["zotero"].get("DOI")) != expected):
            stats["disagreement"] += 1
            continue
        try:
            proof = _proof(Path(folder) / slug / "text.md", expected)
        except (OSError, UnicodeError):
            proof = None
        if not proof:
            stats["missing_publisher_proof"] += 1
            continue
        output[slug] = dict(p, doi=expected, doi_status="verified", doi_verified=True, doi_evidence={
            **proof, "text_sha256": source["sha256"], "previous": p["doi_status"]})
        stats["restored" if p["doi_status"] == "missing" else "confirmed"] += 1
    return output, dict(stats)


if __name__ == "__main__":
    from . import build_knowledge_graph as b
    papers = {b.text(p["slug"]): p for p in json.loads(b.INDEX.read_bytes())}
    _, counts = project(b.INDEX.parent, papers, b.db_rows(b.DB)["papers"])
    print(json.dumps(counts, ensure_ascii=False))
