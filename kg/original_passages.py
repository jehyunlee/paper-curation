"""Bounded local text.md lookup. No model inputs or generated paraphrases."""
import re

if __package__:
    from . import claim_evidence, query_intent
else:
    import claim_evidence, query_intent

REQUEST = re.compile(r"(?:원문|전문)(?:에서|으로|을\s*찾|의?\s*(?:근거|문장|인용|검색|발췌))|text\.md\b", re.I)
_HINTS = {
    "limitation": r"limit(?:ation|ed)|caveat|however|cannot|did not|unable|한계|제한|못했",
    "how": r"experiment|dataset|sample|participant|trained|evaluat|setup|실험|데이터|표본",
    "achievement": r"result|improv|achiev|outperform|increase|decrease|성능|향상|결과",
}
MAX_CHARS = 1_000_000


def _lines(path):
    with path.open(encoding="utf-8") as stream:
        data = stream.read(MAX_CHARS + 1)
    if len(data) > MAX_CHARS:
        data = data[:MAX_CHARS].rpartition("\n")[0]
    fenced = comment = False
    for number, raw in enumerate(data.splitlines(), 1):
        line = raw.strip()
        if comment or "<!--" in line:
            comment = "-->" not in line
            continue
        if line.startswith(("~~~", "\x60" * 3)):
            fenced = not fenced
            continue
        if fenced:
            continue
        if re.fullmatch(r"#*\s*(?:\d+\.?\s*)?(?:references|bibliography|참고문헌)", line, re.I):
            break
        if line.startswith(("#", "![", "<", "[^", "|")):
            continue
        for part in re.split(r"(?<=[.?!。])\s+(?=[A-Z가-힣])", line):
            if 18 <= len(part) <= 600:
                yield number, part


def _matches(requested, quote):
    observed = claim_evidence.measurements(quote)
    return all(any(not fact.get("ambiguous") and
                   all(not target[key] or target[key] == fact[key] for key in ("value", "unit", "metric", "direction"))
                   for fact in observed) for target in requested)


def find(corpus, view, context, keys, question, terms):
    nodes = view["nodes"]
    candidates = [k for k in keys if nodes[k]["kind"] == "paper"][:12]
    subject = question
    for key in candidates:
        subject = re.sub(re.escape(nodes[key]["label"]), " ", subject, flags=re.I)
    identifiers = {w.lower() for w in re.findall(r"[a-zA-Z][a-zA-Z0-9_-]{2,}", subject)
                   if not claim_evidence.metric_names(w) and w.lower() not in {"text", "the", "and", "from"}}
    metrics = claim_evidence.metric_names(subject)
    hint = _HINTS.get(query_intent.section(question))
    amounts = claim_evidence.measurements(subject)
    words = [w for w in terms if w not in {"원문", "전문", "text", "md", "근거", "문장", "발췌", "인용", "검색"}]
    found, read = [], 0
    for k in candidates:
        node = nodes[k]
        try:
            review, url = corpus._review_path(node)
            if not review or (corpus.papers_root / node["slug"]).is_symlink():
                continue
            path = corpus.papers_root / node["slug"] / "text.md"
            if path.is_symlink() or not path.is_file():
                continue
            best = None
            for number, quote in _lines(path):
                folded = quote.casefold()
                if identifiers and not any(word in folded or word in node["label"].casefold() for word in identifiers):
                    continue
                if metrics and not metrics.issubset(claim_evidence.metric_names(quote)):
                    continue
                if amounts and not _matches(amounts, quote):
                    continue
                hits = sum(w in quote.casefold() for w in words)
                score = hits + 3 * bool(hint and re.search(hint, quote, re.I)) + 4 * bool(metrics or amounts)
                if score and (best is None or score > best[0]):
                    best = (score, number, quote)
            read += 1
            if best:
                found.append((*best, k, url))
        except (OSError, UnicodeError, RuntimeError):
            continue
    citations, lines = [], []
    for _, number, quote, key, url in sorted(found, key=lambda row: -row[0])[:5]:
        sid = f"G{len(citations) + 1}"
        citations.append(dict(id=sid, node_id=key, label=nodes[key]["label"], kind="paper",
                              url=url, in_scope=key in view["view_nodes"], excerpt=quote,
                              original_line=number))
        lines.append(f"text.md {number}행 [{sid}]\n{quote}")
    summary = (f"후보 {len(candidates)}편 중 원문 {read}편을 검색했습니다. "
               + (f"관련 문장 {len(lines)}개를 그대로 표시합니다." if lines else "조건에 맞는 문장을 찾지 못했습니다."))
    context.update(retrieval="original-passages", answer_plan="로컬 원문 문장 검색", local_only=True,
                   reviewed_candidates=len(candidates), original_count=read, matched_count=len(found),
                   direct_answer="\n\n".join(["**핵심 답변**\n" + summary, *lines]))
    return [], citations, context
