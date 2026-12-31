"""Remove the old review rubric from existing listings, without rebuilding them.

Only the caller's replace callback can write. Paper reviews, search data,
scientific text and relevance scores are deliberately outside this migration.
"""
from __future__ import annotations

import json
from pathlib import Path
import re
from typing import Callable


_RUBRIC = {"novelty", "technical", "technical_soundness", "significance", "clarity", "overall"}
_TOPIC_FILES = ("_category_summaries.json", "MOC_Categories.md", "index.html", "network.html")
_MOC = re.compile(
    r"^(- \[\[papers/[^\r\n]+/review\|[^\r\n]*\]\]) — score: \d+(?:\.\d+)?(?=[ \t]*\r?$)", re.M)
# Match just the generated card components. An ordinary Evaluation section
# discussing the paper's experiments cannot match without the rubric markup.
_CARD_SCORE = re.compile(r'(<div class="paper-card"[^<>]*?) data-score="[^"]*"')
_BADGE = re.compile(r'(?:[ \t]*\r?\n[ \t]*)?<span class="paper-score">[^<]*</span>')
_EVALUATION = re.compile(
    r'(?:\r?\n[ \t]*)?<div class="section">\s*'
    r'<div class="section-label">Evaluation</div>\s*'
    r'(?=<div class="scores">|<p class="verdict">)'
    r'(?:<div class="scores">(?:\s*<span class="score-badge">[^<]*</span>)+\s*</div>\s*)?'
    r'(?:<p class="verdict">[^<]*</p>\s*)?</div>')
_STYLE = re.compile(r'^[ \t]*\.(?:paper-score|scores|score-badge|verdict) \{[^{}\r\n]*\}[ \t]*\r?\n?', re.M)
_SORT_BUTTON = re.compile(
    r'''[ \t]*<button class="sort-btn" onclick="sortCards\('score','(?:asc|desc)'\)">[^<]*</button>\r?\n?''')
_SORT_VALUE = re.compile(
    r"let va, vb;\s*if \(key === 'date'\) \{ va = a\.dataset\.date \|\| ''; vb = b\.dataset\.date \|\| ''; \}"
    r"\s*else \{ va = parseFloat\(a\.dataset\.score\) \|\| 0; vb = parseFloat\(b\.dataset\.score\) \|\| 0; \}")
_NODES = re.compile(r"^const nodesRaw\s*=\s*(\[[^\r\n]*\]);[ \t]*\r?$", re.M)


def _paths(docs):
    yield docs / "papers" / "_papers_index.json"
    yield docs / "_papers_index.json"
    yield docs / "ai4s" / "_all_papers.json"
    for folder in sorted(docs.iterdir()):
        if (folder.name.startswith(".") or folder.name in {"papers", "notes", "public"}
                or folder.is_symlink() or not folder.is_dir()):
            continue
        for name in _TOPIC_FILES:
            yield folder / name


def _clean_paper(record):
    changed = "score" in record or "verdict" in record
    record.pop("score", None)
    record.pop("verdict", None)
    scores = record.get("scores")
    if isinstance(scores, dict) and scores.keys() & _RUBRIC:
        for key in _RUBRIC:
            scores.pop(key, None)
        if not scores:
            record.pop("scores")
        changed = True
    return changed


def _metadata(path, raw, stats):
    rows = json.loads(raw)
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise ValueError(f"Unexpected topic metadata: {path}")
    count = 0
    if path.name == "_category_summaries.json":
        for category in rows:
            if "avg_score" in category:
                del category["avg_score"]
                count += 1
                stats["summary_categories"] += 1
            for paper in category.get("papers") or []:
                if isinstance(paper, dict) and _clean_paper(paper):
                    count += 1
                    stats["summary_papers"] += 1
    else:
        count = sum(_clean_paper(paper) for paper in rows)
        stats["paper_records"] += count
    if not count:
        return raw
    # The three legacy indexes and the summaries use UTF-8 and indent=2.
    indent = re.match(r"^\[\r?\n([ \t]+)\{", raw)
    data = json.dumps(rows, ensure_ascii=False, indent=indent[1] if indent else None)
    if "\r\n" in raw:
        data = data.replace("\n", "\r\n")
    return data + raw[len(raw.rstrip()):]


def _listing(raw, stats):
    if 'class="paper-card"' not in raw and "function sortCards(" not in raw:
        return raw
    page, n = _CARD_SCORE.subn(r"\1", raw)
    stats["cards"] += n
    page = _BADGE.sub("", page)
    page, n = _EVALUATION.subn("", page)
    stats["evaluation_sections"] += n
    page = _STYLE.sub("", page)
    page = _SORT_BUTTON.sub("", page)
    # Keep the original date button signature so other scripts are unaffected.
    page = _SORT_VALUE.sub("const va = a.dataset.date || '', vb = b.dataset.date || '';", page)
    if page != raw:
        stats["topic_pages"] += 1
    return page


def _network(raw, stats):
    match = _NODES.search(raw)
    if not match:
        return raw
    nodes = json.loads(match[1])
    count = 0
    for node in nodes:
        if "score" in node:
            del node["score"]
            count += 1
    page = raw
    if count:
        stats["network_nodes"] += count
        encoded = json.dumps(nodes, ensure_ascii=False).replace("</", r"<\/")
        page = raw[:match.start(1)] + encoded + raw[match.end(1):]
    # Never rewrite links, similarity weights, stored connection text, or the
    # ranking code. Only these three literal fragments render a review rating.
    for name in ("d", "n"):
        page = page.replace(name + r".year+' \u00B7 score:'+" + name + ".score", name + ".year")
    page = page.replace('d.year+" &middot; score:"+d.score', 'd.year')
    page = page.replace('#tooltip .tt-score {', '#tooltip .tt-swatch {')
    page = page.replace('class="tt-score"', 'class="tt-swatch"')
    if page != raw:
        stats["network_pages"] += 1
    return page


def migrate_topics(docs: Path, replace: Callable[[Path, bytes], None]) -> dict:
    """Call replace exactly once per changed file. Pass a collector for a dry run."""
    stats = dict(changed=0, paper_records=0, summary_categories=0, summary_papers=0,
                 moc_links=0, cards=0, evaluation_sections=0, topic_pages=0,
                 network_nodes=0, network_pages=0)
    docs = Path(docs)
    if docs.is_symlink():
        raise ValueError(f"Refusing linked docs directory: {docs}")
    for path in _paths(docs):
        if path.parent.is_symlink() or path.is_symlink():
            raise ValueError(f"Refusing linked topic input: {path}")
        if not path.is_file():
            continue
        raw = path.read_bytes().decode("utf-8")
        if path.suffix == ".json":
            updated = _metadata(path, raw, stats)
        elif path.name == "MOC_Categories.md":
            updated, count = _MOC.subn(r"\1", raw)
            stats["moc_links"] += count
        elif path.name == "network.html":
            updated = _network(raw, stats)
        else:
            updated = _listing(raw, stats)
        if updated != raw:
            replace(path, updated.encode("utf-8"))
            stats["changed"] += 1
    return stats
