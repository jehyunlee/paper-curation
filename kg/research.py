"""Institution surveys using the KG's paper-scoped bibliographic affiliations."""
from __future__ import annotations

import re
import sqlite3
import unicodedata
from collections import defaultdict
from contextlib import closing
from datetime import datetime
from functools import lru_cache

if __package__:
    from . import institutions, retrieval, review_passages, works, period as period_filter
    from .affiliations import RESOLVED_SOURCES, confirmed
else:
    import institutions
    import period as period_filter
    import retrieval
    import review_passages
    import works
    from affiliations import RESOLVED_SOURCES, confirmed


SURVEY = re.compile(r"현황|동향|흐름|추이|변천|연구사|성과|지금까지|이제까지|시간순|연도별|주제별|주제순|연대기|연구.{0,12}(?:정리|종합|요약)|\b(?:overview|progress|trends?|timeline|survey|state of the art)\b", re.I)
ALIASES = {"구글 딥마인드": "google deepmind", "구글딥마인드": "google deepmind",
           "구글": "google", "딥마인드": "google deepmind", "마이크로소프트": "microsoft",
           "오픈에이아이": "openai", "삼성전자": "samsung electronics"}
NOISE = set(("현재 최근 지금까지 이제까지 연구 연구들 발표 발표한 수행한 출간한 논문 논문들 기관 소속 성과 현황 동향 흐름 추이 변천 과정 분야 "
             "상황 알려 정리 설명 설명해 요약 알려줘 줘 해줘 보고서 주제별 주제순 시간순 연대기 연도별 가량 분량 단어 진행한 "
             "and the for from of at on in by what is research status overview progress trends trend timeline survey publications papers state art").split())
# A request verb never names a subject: '정리해줘', '요약해 주세요', '보여줄래'. As a subject term it
# matched no paper, so the whole survey came back empty.
REQUEST = re.compile(r"(?:줘|줘요|주세요|주십시오|줄래|줄래요|주실래요|주겠어요|주시겠어요)$")


def _subject_term(term):
    if len(term) < 2 or term in NOISE or REQUEST.search(term):
        return False
    # '정리해 주세요' leaves '정리해'; '분해' or '이해' stay subjects.
    stem = re.sub(r"(?:해|하여|해서)$", "", term)
    return stem == term or stem not in NOISE


SCIENTIST = re.compile(r"\b(?:(?:ai|artificial intelligence) (?:co )?|co )scientists?\b|(?:ai|인공지능) (?:공동 )?과학자|자율 (?:과학자|연구)|과학 연구 자동화")
# Rank named systems above surveys and narrower research tasks. "AI" alone never qualifies.
CONCEPTS = (
    (12, r"co ?scientists?|공동 과학자"),
    (9, r"ai scientists?|ai 과학자|인공지능 과학자|자율 (?:ai )?과학자|과학적 문제.{0,90}가설 생성"),
    (7, r"autonomous (?:scientific discovery|research|mathematics research)|automated (?:ai |scientific )?research|research automation|agents? for scientific discovery|자율(?:적)? (?:ai )?연구|과학 연구 자동화|과학적 가설|가설 생성|연구 에이전트"),
    (8, r"accelerating scientific research with"),
    (4, r"scientific agents?|agentic science|scientific reasoning|scientific discovery agents?|scientific review|과학 연구.{0,16}에이전트"),
)


_norm = institutions.normalize

# Match the relation as a phrase. "저자 식별", "연구 참여자" and "내용 분석"
# can themselves be research topics, so none belongs in the shared NOISE list.
_AUTHOR = r"(?:공동\s*저자|공저자|저자)"
_PEOPLE = rf"(?:소속\s*)?(?:{_AUTHOR}|연구진|연구자|연구원|연구팀)(?:들)?(?:이|가|은|는)?"
_AS_AUTHOR = rf"{_AUTHOR}\s*으?로서?"
_AUTHORSHIP = re.compile(
    rf"(?<!\w)(?:(?:{_PEOPLE}\s+(?:{_AS_AUTHOR}\s*)?|{_AS_AUTHOR}\s*)"
    r"(?:참여(?:한|했던|하는)|저술한|집필한|공저한|작성한|발표한|출간한|게재한|쓴)(?=\s|$|논문|연구)"
    rf"|{_PEOPLE}\s+어떤\s*연구를?\s*했는지"
    rf"|소속\s*{_AUTHOR}들?(?:의)?(?=\s+(?:연구|논문)))")
_SPECIFIC_ROLE = re.compile(
    r"(?<!\w)(?:공동\s*)?(?:(?:제\s*)?\d+|제일|첫(?:\s*번째)?|교신|책임|주|단독|마지막|수석)\s*저자"
    r"(?:로|가|인|만|의|는|\s*(?:논문|역할|참여|한정|제한|$))|"
    r"\b(?:first|corresponding|lead|last|sole) authors?\b")
_PAPER_SUMMARY = re.compile(r"(?:논문|연구).{0,32}(?:정리|종합|요약)")


def asks_authorship(question) -> bool:
    """Does the user explicitly ask for papers by affiliated authors?"""
    text = _norm(question)
    return bool(_AUTHORSHIP.search(text) or _SPECIFIC_ROLE.search(text))


def _intent(view, question, selected, *, purpose=""):
    if not purpose and not SURVEY.search(question) and not (
            _PAPER_SUMMARY.search(question) and asks_authorship(question)):
        return None
    text = _norm(period_filter.subject(question))
    for alias, canonical in ALIASES.items():
        text = text.replace(alias, canonical)
    text = re.sub(r"(?<=[a-z0-9가-힣])(?:에서의|에서는|에서|으로|의|은|는|을|를)(?= |$)", "", text)
    text = re.sub(r"(?<=[a-z0-9])(?:이|가)(?= |$)", "", text)
    text = re.sub(r"(?<!google )\bdeepmind\b", "google deepmind", text)
    match = institutions.Directory(view).resolve(text, selected, NOISE, named_only=purpose == "ranking")
    if not match:
        return None
    label, roots, subject = match
    if roots and _SPECIFIC_ROLE.search(subject):
        return ("서지 소속만으로는 요청한 저자 역할을 확인할 수 없습니다. "
                "저자 순서나 역할을 제한하지 않는 기관별 연구로 질문해 주세요.", [], set(), False)
    # Only after resolving an institution, remove its detached particle and
    # the authorship request. Keep intervening subject terms and dates intact.
    subject = _AUTHORSHIP.sub(" ", subject)
    subject = re.sub(r"(?<!\w)(?:에서는?|참여한|참여했던|(?:분야|주제|연도|시기)별로?)(?=\s|$)", " ", subject)
    subject = re.sub(r"(?<!\w)(연구|논문)들?\s*(?:주요\s*)?내용들?(?=\s|$|정리|요약|종합)", r"\1 ", subject)
    subject = re.sub(r"(?:최근|최신)\s*(?:\d+\s*년(?:간)?)?", " ", subject)
    subject = re.sub(r"\b\d+(?: \d+)?\s*(?:단어|어절|words?)\b|(?:현황|동향|성과|흐름|추이|연구사)(?:인가요|입니다|이야|이니)?", " ", subject)
    if not purpose:
        subject = retrieval.join_subject_phrases(subject)
    terms = {t for t in subject.split() if _subject_term(t)}
    return label, roots, terms, bool(SCIENTIST.search(subject))


def linked_papers(link, paper_ids):
    """Retain paper-specific support only. A job on a different paper is not evidence."""
    support = link.get("papers")
    if not isinstance(support, dict):
        return
    for slug, record in support.items():
        if slug not in paper_ids or not isinstance(record, dict):
            continue
        sources = record.get("sources")
        if isinstance(sources, list) and any(s in RESOLVED_SOURCES for s in sources):
            yield paper_ids[slug]


def _publications(view, roots, *, by_author=False):
    """Follow child→parent and paper→institution backwards. Never infer from an author's other jobs."""
    seen, stack, candidates = set(), list(roots), set()
    papers = defaultdict(set)
    while stack:
        key = stack.pop()
        if key in seen:
            continue
        seen.add(key)
        for edge in view["adjacent"].get(key, ()):
            if edge["target"] != key:
                continue
            other = edge["source"]
            node = view["nodes"][other]
            if edge["relation"] == "part_of" and node["kind"] in {"institution", "institution_parent"}:
                stack.append(other)
            if edge["relation"] != "affiliated_with" or node["kind"] != "paper":
                continue
            candidates.add(other)
            if not confirmed(edge) or (by_author and not edge.get("author_linked")):
                continue
            papers[other].add(view["nodes"][key]["label"])
    return papers, len(candidates)


def _score(node, terms, scientist, *, patterns=None):
    title, summary = _norm(node["label"]), _norm(node.get("essence", ""))
    if scientist:
        score = max((w + (3 if re.search(pattern, title) else 0)
                     for w, pattern in CONCEPTS if re.search(pattern, title + " " + summary)), default=0)
        if score and re.search(r"survey|perspective|동향|서베이|병목을 해결", title + " " + summary):
            score -= 2
        if score and re.search(r"전 과정|실행 기반|workflow|가설 생성.{0,35}실험 수행", summary):
            score += 2
        return score
    if not terms:
        return 1
    category = _norm(node.get("classifications", {}))
    values = []
    for term in terms:
        def contains(field):
            if patterns and term in patterns:
                return patterns[term].search(field)
            return term in field if re.search("[가-힣]", term) else " " + term + " " in " " + field + " "
        values.append(6 if contains(title) else 3 if contains(summary) else 1 if contains(category) else 0)
    if patterns and not all(values):
        return 0  # An alias cannot satisfy an unrelated qualifier.
    return sum(values) if sum(bool(v) for v in values) * 3 >= len(values) * 2 else 0


@lru_cache(maxsize=16384)
def _date(raw):
    text = str(raw or "").strip().split("T")[0]
    for fmt, precision in (("%Y-%m-%d", 10), ("%Y/%m/%d", 10), ("%m/%d/%Y", 10), ("%m/%Y", 7), ("%B %d, %Y", 10),
                           ("%Y.%m.%d", 10), ("%Y.%m", 7), ("%Y-%m", 7), ("%Y", 4)):
        try:
            return datetime.strptime(text, fmt).date().isoformat()[:precision]
        except ValueError:
            continue
    return ""


def _metadata(root, slugs):
    # Use a fixed, local, read-only source for more precise dates and publication type.
    db = root.parent / ".cache" / "bibliography.sqlite3"
    if not slugs or not db.is_file() or not db.resolve().is_relative_to(root.parent):
        return {}
    try:
        with closing(sqlite3.connect(db.resolve().as_uri() + "?mode=ro", uri=True, timeout=1)) as conn:
            rows = conn.execute("SELECT slug, publication_date, journal_name, document_type FROM papers")
            return {slug: (_date(date), venue or "", kind or "") for raw, date, venue, kind in rows
                    if (slug := unicodedata.normalize('NFC', raw)) in slugs}
    except sqlite3.Error:
        return {}


_SUPPLEMENT_NAMES = {**review_passages.SECTIONS, "overview": "essence", "개요": "essence",
                     "how (method)": "how", "how (methods)": "how", "methodology": "how",
                     "독창성 및 차별성": "originality", "연구 성과": "achievement", "주요 결과": "achievement"}
_SUPPLEMENT_LABELS = {"essence": "개요", "originality": "독창성", "how": "연구 방법",
                      "achievement": "주요 성과", "limitation": "한계"}
_BULLET = re.compile(r"^(?:[-+*]|\d+[.)])\s+")
_TOPIC = re.compile(r"^\*\*([^*]{1,70})\*\*\s*[:：]\s*")


def review_extracts(raw):
    """One complete public paragraph or list entry per section, never generated prose."""
    chosen, seen = {}, set()
    # The corpus reader caps raw text at 64k. Never use the potentially cut last line.
    if len(raw) >= 64000:
        raw = raw[:64000].rpartition("\n")[0]
    for key, start, block in review_passages.blocks(raw, section_names=_SUPPLEMENT_NAMES, strict=True):
        if key not in _SUPPLEMENT_LABELS or key in chosen:
            continue
        lines = block.splitlines()
        for index, line in enumerate(lines):
            # A wrapped paragraph may put a negation or caveat on another
            # line. Only accept standalone paragraphs and whole list items.
            if index and lines[index-1].strip() and not _BULLET.match(line.strip()):
                continue
            following = lines[index+1].strip() if index+1 < len(lines) else ""
            if following and not _BULLET.match(following):
                continue
            text = _BULLET.sub("", line.strip())
            # Older reviews put a numbered list on one physical line. Stop at
            # the next titled item, not at an arbitrary character or decimal.
            text = re.split(r"(?<=[.!?。])\s+(?=\d+[.)]\s+\*\*)", text, maxsplit=1)[0]
            if not review_passages.safe_excerpt(text) or "…" in text or "..." in text:
                continue
            label = _SUPPLEMENT_LABELS[key]
            if topic := _TOPIC.match(text):
                label += " · " + topic[1]
                text = text[topic.end():].strip()
            if (not 6 <= len(text) <= 500 or text in seen or text.startswith(("*", "_", "#", "!", "|", ">"))
                    or text.endswith((":", "：", ",", ";", "→")) or not re.search(r"[가-힣A-Za-z]", text)):
                continue
            # Do not separate a finding from a qualification wrapped onto the next line.
            if re.match(r"(?:단[, ]|다만|그러나|하지만|반면|한편|예외|but\b|however\b|except\b)",
                        _BULLET.sub("", following), re.I):
                continue
            chosen[key] = {"label": label, "text": text, "line": start+index}
            seen.add(text)
            break
    return [chosen[key] for key in _SUPPLEMENT_LABELS if key in chosen]


def supplement(corpus, scope, selected, cited, excluded):
    """Account for selected papers without adding unverified claims to citations or history."""
    used = {c["node_id"] for c in cited if c.get("kind") == "paper"}
    nodes = None
    items = []
    for paper in selected:
        if paper.get("kind") != "paper" or paper["node_id"] in used:
            continue
        used.add(paper["node_id"])
        if nodes is None:
            nodes = corpus._view(scope)["nodes"]
        node = nodes.get(paper["node_id"])
        sections = []
        if node and node.get("kind") == "paper":
            raw, url = corpus._review(node, [], raw=True)
            if raw and url and url == paper.get("url"):
                sections = review_extracts(raw)
        items.append(dict(paper, sections=sections,
                          reason="validation" if paper["id"] in excluded else "not_cited"))
    return items


def _review_sections(text):
    """Prefer results and caveats to front matter, captions and related-paper mentions."""
    parts = re.split(r"(?m)^#{2,3}[ \t]+(.+)$", text)
    output = []
    for heading, body in zip(parts[1::2], parts[2::2]):
        if not re.match(r"Achievement|How\b|Limitation|성과|한계|방법", heading, re.I):
            continue
        lines = [line.strip().replace("**", "") for line in body.splitlines()
                 if line.strip() and not line.lstrip().startswith(("!", "*Fig", "|", "<"))]
        if lines:
            output.append(heading.strip() + "\n" + "\n".join(lines)[:650 if heading.startswith("Achievement") else 320])
    return "\n".join(output)


def survey(corpus, view, question, selected, context, max_sources, max_chars):
    intent = _intent(view, question, selected)
    if not intent:
        return None
    label, roots, terms, scientist = intent
    if not roots:
        context.update(retrieval="institution-survey", institution="선택할 기관",
                       plan_error=label, matched_count=0)
        return [], [], context
    papers, total = _publications(view, roots)
    by_author = asks_authorship(question)
    eligible = _publications(view, roots, by_author=True)[0] if by_author else papers
    nodes = view["nodes"]
    patterns = {t: retrieval.SUBJECT_PATTERNS[t] for t in terms if t in retrieval.SUBJECT_PATTERNS}
    scored = {k: score for k in papers
              if (score := _score(nodes[k], terms, scientist, patterns=patterns)) > 0}
    records = _metadata(corpus.root, {nodes[k].get("slug") for k in scored})
    dates, venues = {}, {}
    for key in scored:
        node = nodes[key]
        date, venue, kind = records.get(node.get("slug"), ("", "", ""))
        dates[key] = date or _date(node.get("date"))
        publication = {"preprint": "프리프린트", "blogPost": "소개 글", "conferencePaper": "학회 논문",
                       "journalArticle": "학술지 논문"}.get(kind, kind)
        if re.search(r"\bblog\b", venue, re.I):
            publication = "소개 글"
        venues[key] = " · ".join(filter(None, (venue, publication)))
    years = period_filter.resolve(question, (dates[k] for k in scored if k in eligible), context)
    if years is not None:
        scored = {k: score for k, score in scored.items() if dates[k][:4] in years}
    period = period_filter.describe(context)
    # Cover the timeline first, then fill the remaining slots by topical relevance.
    # Prefer the version that actually supports the requested participation.
    ranked = sorted(scored, key=lambda k: (k not in eligible, -scored[k],
                                            -int(dates[k].replace("-", "").ljust(8, "0")), k))
    representatives = {}
    for key in ranked:
        representatives.setdefault(works.key(nodes[key]), key)
    ranked = list(representatives.values())
    qualified = [k for k in ranked if k in eligible]
    by_year = {}
    for k in qualified:
        if dates[k]:
            by_year.setdefault(dates[k][:4], k)
    chosen = list(dict.fromkeys([*by_year.values(), *qualified]))[:min(10, max_sources - 1)]
    def chronological(k):
        return (dates[k] or "9999").ljust(10, "~"), -scored[k], k

    chosen.sort(key=chronological)
    # Surface additional matches separately. They are neither sent to the model nor counted as citations.
    remaining = [k for k in ranked if k not in chosen][:40]
    additional = []
    for key in sorted(remaining, key=chronological):
        _, url = corpus._review_path(nodes[key])
        reference = " · ".join(filter(None, (dates[key], nodes[key]["label"][:350], venues[key])))
        if key not in eligible:
            reference = "저자 소속 미연결 · " + reference
        additional.append({"label": reference, "node_id": key, "url": url,
                           "affiliations": sorted(eligible.get(key) or papers[key])})
    context.update(retrieval="institution-survey", institution=label, affiliation_candidates=total,
                   institution_papers=len(papers), additional_papers=additional,
                   matched_count=len(ranked), retrieved_nodes=len(chosen))
    scope = (f"{label} 및 산하 기관에 연결된 자료 {total}건 중 "
             f"소속 미확인 {total - len(papers)}건을 제외한 {len(papers)}건을 검색했습니다. ")
    if scientist or terms:
        topic = "AI Scientist" if scientist else " · ".join(sorted(terms))[:100]
        scope += f"연구 주제는 ‘{topic}’입니다. "
    else:
        scope += "연구 주제를 제한하지 않았습니다. "
    scope += period + f"중복을 제거한 후보는 {len(ranked)}건입니다. "
    if by_author:
        context["author_linked_count"] = len(qualified)
        scope += f"논문별 저자 소속이 KG에 연결된 자료는 {len(qualified)}건입니다. "
        if len(qualified) < len(ranked):
            scope += f"저자 소속이 연결되지 않은 {len(ranked) - len(qualified)}건은 본문에서 제외했습니다. "
    if chosen:
        scope += f"공동 연구를 포함해 대표 자료 {len(chosen)}건을 선별했습니다."
    sources = [{"id": "G1", "title": label + " 서지 검색 범위", "text": scope}]
    citations = [{"id": "G1", "node_id": None, "label": sources[0]["title"], "kind": "graph", "in_scope": True}]
    budget = (max_chars - len(scope) - 100) // max(1, len(chosen))
    for key in chosen:
        node = nodes[key]
        title = node["label"][:350]
        date = dates[key] or "날짜 미상"
        authors = node.get("authors") or []
        author = str(authors[0] if isinstance(authors, list) and authors else authors or "")[:100]
        in_view = key in view["view_nodes"]
        review, url = corpus._review(node, [], raw=True)
        affiliation = "논문별 저자 소속 " if by_author else "서지 소속 "
        facts = [" ".join(title.split()), " ".join(f"발표일 {date} · {venues[key]} · 첫 저자 {author}".split()),
                 affiliation + ", ".join(sorted(eligible[key])), f"현재 화면 표시 여부 {in_view}",
                 node.get("essence", ""), _review_sections(review)]
        sid = "G" + str(len(sources) + 1)
        sources.append({"id": sid, "title": title, "text": "\n".join(facts)[:budget - len(title) - 30]})
        reference = " · ".join(filter(None, (date, author, title, venues[key])))
        citations.append({"id": sid, "node_id": key, "kind": "paper", "label": reference, "date": date,
                          "publication": venues[key], "affiliations": sorted(eligible[key]),
                          "in_scope": in_view, **({"url": url} if url else {})})
    return sources, citations, context


def empty_reason(context):
    if not context.get("institution_papers"):
        return "현재 범위에서 기관 소속을 확인할 수 있는 논문이 없습니다."
    if context.get("matched_count") and context.get("author_linked_count") == 0:
        return "기관의 전체 연구 현황을 요청하면 논문에 기관이 표기된 자료까지 살펴볼 수 있습니다."
    return "지정한 검색 조건에 맞는 논문을 찾지 못했습니다."


def long_form(question, count, tokens):
    """Respect explicit short answers and small user-selected output limits."""
    length = re.search(r"(\d+)\s*(단어|어절|자|words?)", question.replace(",", ""), re.I)
    if length and int(length[1]) < (2500 if length[2] == "자" else 600):
        return False
    return (count >= 3 and (tokens is None or tokens >= 4096)
            and not re.search(r"간단|간략|짧게|한\s*줄|한\s*문장|요점만|핵심만|brief|short", question, re.I))


def instructions(count, detailed):
    if not detailed:
        return ("자료의 발표일과 서지 소속을 기준으로 핵심 연구를 연결해 간결히 설명하세요. "
                "근거가 적으면 한계와 자료 공백을 명시하세요. G1은 서버가 표시합니다.")
    return (
        "한국어로 읽히는 연구 동향 분석을 작성하세요. 목표는 약 1,000단어(공백 기준 900~1,100어절)입니다. "
        "사용자가 명시한 분량과 구성은 우선합니다. 첫 문장에 질문의 기관명과 핵심 연구의 이름, 무엇이 달라졌는지를 밝히고, 발표 시간순 또는 요청한 주제순으로 "
        "무엇을 새롭게 검증했는지 앞뒤 연구를 연결하세요. 마지막 단락에서 현재 확인된 범위와 가장 중요한 미해결 문제를 종합하세요. "
        "자료가 적으면 억지로 늘리지 마세요. 소속은 참여 근거입니다. 공동 연구를 단독 성과로, 소개 글과 프리프린트를 "
        "동료 심사 논문으로 서술하지 마세요. 같은 성과의 여러 출판본은 구별하되 중복 집계하지 마세요. "
        "연도만 있는 자료의 월일이나 선후 관계를 추정하지 마세요. 병렬 연구와 같은 시스템의 후속 연구를 구분하세요.\n"
        f"대표 자료 {count}건을 논문별로 한 단락씩 다루세요. 근거가 없는 자료는 빼세요. G1은 서버가 표시하므로 제외하세요. "
        "각 claim은 논문 하나의 근거를 중심으로 한 단락입니다. evidence_id는 해당 자료에서 결과를 뒷받침하는 "
        "발췌문 앞에 붙은 ID(예: G2.1)를 정확히 고르세요. 직접 인용과 번호 표시는 서버가 처리합니다. "
        "heading은 핵심 변화가 드러나는 짧은 한글 소제목이며 날짜는 서버가 붙입니다. "
        "text는 앞선 연구와의 연결점, 연구명과 문제를 다룬 두 문장, findings는 접근법과 관찰 결과를 구체적 사례나 수치로 "
        "설명하는 두세 문장, significance는 의미와 검증 한계를 짚는 두 문장입니다. "
        "findings 첫 문장은 표의 주요 결과입니다. 가장 중요한 관찰 결과와 그 조건을 40자 안팎의 한 문장으로 먼저 쓰고, 세부 방법은 뒤에 쓰세요. "
        "세 필드를 합치면 자연스럽게 이어지는 85~100어절의 한 단락이 되도록 쓰세요. 전문 용어는 쉬운 한국어로 풀어 쓰세요. "
        "무관한 연구 사이에 인과관계를 만들지 마세요. 바로 앞 논문과 억지로 비교하지 말고 같은 연구 질문을 다룬 자료끼리 연결하세요. "
        "연구명이나 고유명사 외에는 영어 표현을 섞지 마세요. 연구 현황을 이해하는 데 불필요한 실험 절차나 약품 목록은 생략하세요."
    )


def sections(request, *, split_codex=False):
    """Split surveys at paper boundaries, keeping the original source identifiers."""
    params = request["params"]
    scope, *papers = params["sources"]
    local = request["provider"] == "local"
    if not (local and len(papers) > 5 or request["provider"] == "codex" and split_codex and len(papers) >= 2):
        yield request
        return
    # Give each half the same timeline for orientation. Only its own extracts may be cited.
    outline = "\n".join(" · ".join(src["text"].splitlines()[:2])[:175] for src in papers)
    midpoint = len(papers) // 2
    settings = request["settings"]
    for index, group in enumerate((papers[:midpoint], papers[midpoint:])):
        note = ("첫 두 문장에서 전체 연구 흐름을 요약하고, 첫 사례부터 설명하세요." if index == 0 else
                "전반부와 같은 연구의 다른 출판본이 있다면 연결해 설명하세요. 마지막 significance에서 기관의 연구 전반을 돌아보고 "
                "질문에 대한 결론과 아직 입증하지 못한 점을 명시하세요.")
        length = (f"이 부분의 분량은 약 {90 * len(group)}어절입니다. " if local else
                  f"사용자가 요청한 전체 분량의 {len(group)}/{len(papers)}만 작성하세요. "
                  "따로 분량을 지정하지 않았다면 전체 두 부분 합계 약 1,000어절을 목표로 하세요. ")
        question = (params["question"] + "\n전체 목차(순서 참고용, 근거 아님):\n" + outline +
                    f"\n지금은 전체 글의 {index+1}/2에 해당하는 아래 자료 {len(group)}건만 순서대로 한 단락씩 작성하세요. "
                    + length + note)
        part = {**request, "params": {"question": question, "sources": [scope, *group]}}
        if local:
            part["settings"] = {**settings, "max_output_tokens": settings["max_output_tokens"] // 2}
            part["split_survey"] = True
        yield part


def passages(sources):
    """Expose bounded, addressable passages from each paper, never an unconstrained model quote."""
    excerpts = {}
    blocks = []
    for src in sources[1:]:
        # Title, publication, institutional evidence and current view are metadata, not findings.
        header = src["text"].split("\n", 4)
        body = header.pop() if len(header) == 5 else ""
        sections = re.split(r"(?m)^((?:Achievement|How|Limitation|성과|한계|방법)[^\n]*)\n", body)
        chunks = [sections[0]] + [part for part in sections[2::2]]
        for i, chunk in enumerate((x.strip() for x in chunks if x.strip()), 1):
            ident = f"{src['id']}.{i}"
            excerpts[ident] = (src["id"], chunk)
            header.append(f"[{ident}] {chunk}")
        blocks.append("\n".join(header))
    return excerpts, "\n\n".join(blocks)


def report_schema(ids):
    props = {"evidence_id": {"type": "string", "enum": list(ids)}}
    props.update({k: {"type": "string", "minLength": 1} for k in ("heading", "text", "findings", "significance")})
    section = {"type": "object", "properties": props, "required": list(props), "additionalProperties": False}
    return {"type": "object", "properties": {
        "status": {"type": "string", "enum": ["completed", "insufficient-data"]},
        "claims": {"type": "array", "items": section}},
        "required": ["status", "claims"], "additionalProperties": False}


def cited_paragraph(row, excerpts):
    """Resolve one survey paragraph against the server's passage index."""
    source_id, quote = excerpts[row["evidence_id"]]
    parts = [row[k].strip() for k in ("text", "findings", "significance")]
    content = " ".join(dict.fromkeys(parts))
    heading = row["heading"].strip().strip("*").strip()
    if not all(parts) or not heading or re.search(r"\[G\d+(?:\.\d+)?\]", heading + content):
        raise ValueError("invalid section")
    return {"source_id": source_id, "quote": quote, "text": f"**{heading}**\n{content}",
            "columns": [heading, row["findings"].strip()]}
