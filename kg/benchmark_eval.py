"""Evaluate retrieval evidence only. Gold labels never enter GraphCorpus."""
from collections import Counter
from contextlib import contextmanager
import json
from math import ceil
import os
from pathlib import Path
import re
from statistics import mean, median
from time import perf_counter
import unicodedata
from urllib.parse import unquote

from . import review_passages
from .benchmark_cases import digest, records, review_quote


@contextmanager
def offline(*, local_embed=False):
    """Ignore ambient embedding opt-in. Only this run's explicit flag may enable it."""
    old = os.environ.pop("KG_LOCAL_EMBED", None)
    try:
        if local_embed:
            os.environ["KG_LOCAL_EMBED"] = "1"
        yield
    finally:
        if old is None:
            os.environ.pop("KG_LOCAL_EMBED", None)
        else:
            os.environ["KG_LOCAL_EMBED"] = old


def _plain(text):
    return " ".join(re.sub(r"\*\*|__|`", "", unicodedata.normalize("NFC", text)).split())


def _verbatim(folder, ref, papers):
    slug, quote = ref.get("slug"), ref.get("quote")
    if (not isinstance(slug, str) or slug not in papers or not slug or slug.startswith((".", "_"))
            or Path(slug).name != slug or re.search(r"[\\/\x00-\x1f]", slug)
            or not isinstance(quote, str) or not _plain(quote)):
        return False
    path = folder / slug / "review.md"
    if path.parent.is_symlink() or path.is_symlink() or not path.is_file():
        return False
    section = ref.get("section")
    if "section" in ref and (not isinstance(section, str) or section.strip().casefold() not in review_passages.SECTIONS):
        return False
    line = ref.get("line")
    if "line" in ref and (type(line) is not int or line < 1):
        return False
    text = path.read_text(encoding="utf-8-sig")
    for _, number, passage in review_passages.blocks(text, review_passages.SECTIONS[section.strip().casefold()] if section else None):
        if line is None and quote in passage:
            return True
        if line and 0 <= line - number <= passage.count("\n"):
            tail = passage.split("\n", line - number)[-1]
            if 0 <= tail.find(quote) <= len(tail.partition("\n")[0]):
                return True
    return False


def _independent(rows):
    if not rows:
        raise ValueError("empty independent question list")
    cases = []
    for i, item in enumerate(rows, 1):
        if (not isinstance(item, dict) or set(item) - {"question", "slug", "quote", "section"}
                or not {"question", "slug", "quote"} <= item.keys()):
            raise ValueError(f"invalid independent question at row {i}")
        ref = {k: v for k, v in item.items() if k != "question"}
        cases.append(dict(id=f"independent-{i:03}", task="verbatim", split="heldout",
                          question=item["question"], scope={},
                          expected=dict(slugs=[item["slug"]], evidence=[dict(field="verbatim", **ref)],
                                        conditions=dict(topics=[], years=[]))))
    return cases


def _check_cases(cases, folder, papers):
    seen = set()
    for i, case in enumerate(cases, 1):
        question = case.get("question")
        if not isinstance(question, str) or not question.strip() or len(question) > 4000:
            raise ValueError(f"invalid question at row {i}")
        key = " ".join(unicodedata.normalize("NFKC", question).casefold().split())
        if key in seen:
            raise ValueError(f"duplicate question at row {i}")
        seen.add(key)
        expected = case["expected"]
        for r in expected["evidence"]:
            if r["field"] == "verbatim":
                if r.get("slug") not in expected["slugs"] or not _verbatim(folder, r, papers):
                    raise ValueError(f"invalid verbatim review evidence at row {i}")
            elif r["field"] == "review.md" and r != review_quote(folder, r["slug"], r["section"]):
                raise ValueError("review evidence changed; regenerate the benchmark")


def supports(quote, source):
    text = _plain(source["title"] + "\n" + source["text"])
    return any(_plain(version) and _plain(version) in text
               for version in (quote, json.dumps(quote, ensure_ascii=False)[1:-1]))


def _registry_total(text, count):
    matches = re.findall(r"등록\s*논문(?:은|의?\s*수는?)?\s*([\d,]+)\s*(?:편|건)", text)
    return len(matches) == 1 and matches[0] in (str(count), f"{count:,}")


def _graph_count(citations, sources, count):
    for citation in citations:
        if citation["kind"] == "graph" and citation["id"] in sources:
            try:
                text = sources[citation["id"]]["text"]
                obj = json.loads(text)
            except ValueError:
                if _registry_total(text, count):
                    return True
                continue
            if isinstance(obj, dict) and obj.get("논문 수") == count:
                return True
    return False


def grade(case, response, slug_by_node, papers):
    sources, citations, ctx = response
    by_id = {s["id"]: s for s in sources}
    expected = case["expected"]
    cond = expected["conditions"]
    topics, years = set(cond["topics"]), set(cond["years"])
    conditions = (topics == set(ctx.get("filter_topics") or [])
                  and years == set(ctx.get("filter_years") or []))
    ranks, links, cards = [], {}, {}
    for c in citations:
        if c.get("kind") != "paper":
            continue
        slug = slug_by_node.get(c.get("node_id"))
        row = papers.get(slug)
        if (not row or topics and not topics.intersection(row["topics"])
                or years and row["year"] not in years):
            conditions = False
        if slug and slug not in ranks:
            ranks.append(slug)
            if unquote(c.get("url") or "") == f"/papers/{slug}/index.html":
                if c["id"] in by_id and by_id[c["id"]].get("text"):
                    links[slug] = by_id[c["id"]]
                if isinstance(c.get("excerpt"), str):
                    cards[slug] = _plain(c["excerpt"])
    result = dict(id=case["id"], task=case["task"], split=case["split"],
                  filtered=bool(topics or years), partial_title="clues" in expected,
                  route=ctx.get("retrieval"), top5=ranks[:5], conditions_ok=conditions)
    if case["task"] == "aggregate":
        exact = ctx.get("paper_count") == expected["count"]
        cited = exact and conditions and _graph_count(citations, by_id, expected["count"])
        answer = ctx.get("direct_answer") or ""
        direct = (cited and _registry_total(answer, expected["count"])
                  and any(c["kind"] == "graph" and f"[{c['id']}]" in answer and c["id"] in by_id
                          and _registry_total(by_id[c["id"]]["text"], expected["count"]) for c in citations))
        result.update(actual_count=ctx.get("paper_count"), expected_count=expected["count"],
                      exact_count=exact, scoped_count=exact and conditions,
                      cited_count=cited, direct_count=direct)
    else:
        targets = set(expected["slugs"])
        found = targets.intersection(ranks[:5])
        covered = found.intersection(links)
        quotes = {r["slug"] for r in expected["evidence"] if r["slug"] in covered
                  and supports(r["quote"], links[r["slug"]])}
        # The citation card renders excerpt, not the source title, hidden
        # model context, or a fallback quote. Check every top-five paper.
        shown = {r["slug"] for r in expected["evidence"] if r["slug"] in found
                 and _plain(r["quote"]) and _plain(r["quote"]) in cards.get(r["slug"], "")}
        first = ranks[0] if ranks else None
        result.update(targets=len(targets), found=len(found), linked=len(covered),
                      hit_at_1=first in targets, supported_at_1=first in quotes,
                      excerpt_at_1=first in shown, excerpt_at_5=targets == shown, excerpted=len(shown),
                      quoted=len(quotes), hit_at_5=bool(found), all_at_5=targets == found,
                      cited_at_5=targets == covered, supported_at_5=targets == quotes)
    return result


def summarize(results):
    times = sorted(r["ms"] for r in results)
    summary = dict(n=len(results), errors=sum("error" in r for r in results),
                   mean_ms=round(mean(times), 2), p50_ms=round(median(times), 2),
                   p95_ms=times[ceil(len(times) * 0.95) - 1])
    if "semantic" in results[0]:
        states = Counter(r["semantic"] for r in results)
        skipped = states["not_applicable"] + states["disabled"]
        # A successful query can have zero matches above the cosine threshold.
        summary["semantic"] = dict(success=states["local"], not_applicable=skipped,
                                   failed=len(results) - states["local"] - skipped,
                                   with_hits=sum(r["semantic_hits"] > 0 for r in results),
                                   states=dict(sorted(states.items())))
    closed = [r for r in results if r["task"] not in ("aggregate", "exploratory")]
    examples = [r for r in results if r["task"] == "exploratory"]
    counts = [r for r in results if r["task"] == "aggregate"]
    if closed:
        summary["papers"] = dict(n=len(closed),
                                 **{k: sum(r[k] for r in closed) for k in (
                                     "hit_at_1", "supported_at_1", "excerpt_at_1",
                                     "hit_at_5", "all_at_5", "cited_at_5", "supported_at_5",
                                     "excerpt_at_5", "found", "linked", "quoted", "excerpted", "targets")})
    if examples:
        summary["illustrative_only"] = dict(n=len(examples),
                                            example_hit_at_1=sum(r["hit_at_1"] for r in examples),
                                            example_hit_at_5=sum(r["hit_at_5"] for r in examples),
                                            excerpted=sum(r["excerpted"] for r in examples),
                                            linked=sum(r["linked"] for r in examples),
                                            quoted=sum(r["quoted"] for r in examples))
    if counts:
        summary["aggregate"] = dict(n=len(counts), **{k: sum(r[k] for r in counts)
                                      for k in ("exact_count", "scoped_count", "cited_count", "direct_count")})
    scoped = [r for r in results if r["filtered"]]
    if scoped:
        summary["filters"] = dict(n=len(scoped), matched=sum(r["conditions_ok"] for r in scoped))
    partial = [r for r in closed if r["partial_title"]]
    if partial:
        summary["partial_title"] = dict(n=len(partial), hit_at_5=sum(r["hit_at_5"] for r in partial))
    return summary


def evaluate(dataset, root, folder, split="all", *, local_embed=False):
    from . import snapshots
    from .chat import ChatError, GraphCorpus

    root = Path(root).resolve()
    folder = Path(folder).resolve()
    papers, inputs = records(folder, root.parent / ".cache/bibliography.sqlite3")
    if isinstance(dataset, list):
        items = _independent(dataset)
    elif isinstance(dataset, dict) and isinstance(dataset.get("cases"), list):
        if inputs != dataset.get("inputs"):
            raise ValueError("registry or bibliography changed; regenerate the benchmark")
        items = dataset["cases"]
    else:
        raise ValueError("expected a benchmark object or an independent question list")
    cases = [c for c in items if split == "all" or c["split"] == split]
    if not cases:
        raise ValueError("no questions in selected split")
    _check_cases(cases, folder, papers)
    active = snapshots.resolve(root)
    snapshot_id = active.name if active != root else None
    scope = {"snapshot_id": snapshot_id} if snapshot_id else {}
    results = []
    with offline(local_embed=local_embed):
        start = perf_counter()
        corpus = GraphCorpus(root, folder)
        rev = corpus.revision(scope)
        view = corpus._view(scope)
        warmup_ms = round((perf_counter() - start) * 1000, 2)
        canonical = {unicodedata.normalize("NFC", slug): slug for slug in papers}
        if len(canonical) != len(papers):
            raise ValueError("Ambiguous normalized paper identifier")
        slugs = {k: canonical.get(unicodedata.normalize("NFC", n["slug"]), n["slug"])
                 for k, n in view["nodes"].items() if n["kind"] == "paper"}
        for case in cases:
            start = perf_counter()
            error = None
            try:
                response = corpus.retrieve(case["question"], [], {**case["scope"], **scope})
            except ChatError as exc:
                if exc.status != 400:
                    raise
                response = [], [], {}
                error = exc.status
            ms = round((perf_counter() - start) * 1000, 2)
            row = grade(case, response, slugs, papers)
            row["ms"] = ms
            if local_embed:
                search = response[2].get("search") or {}
                row.update(semantic=search.get("semantic") or "not_applicable",
                           semantic_hits=search.get("semantic_hits", 0))
            if error:
                row.update(error=error, conditions_ok=False)
            results.append(row)
        corpus.check_revision(scope, rev)
    return dict(schema_version=1, benchmark_sha256=digest(dataset), snapshot_id=snapshot_id,
                **({"local_embed": True} if local_embed else {}),
                split=split, warmup_ms=warmup_ms, summary=summarize(results),
                by_task={t: summarize([r for r in results if r["task"] == t])
                         for t in sorted({r["task"] for r in results})},
                by_split={s: summarize([r for r in results if r["split"] == s])
                          for s in sorted({r["split"] for r in results})}, results=results)
