"""Small deterministic routes for explicit bibliographic questions and exact counts."""
from __future__ import annotations

import json
import re
import unicodedata
from collections import Counter
from itertools import zip_longest
from urllib.parse import quote, unquote

if __package__:
    from . import answer_text, claim_evidence, period, research, review_passages, works
else:
    import answer_text, claim_evidence, period, research, review_passages, works


_QUOTED = re.compile(r'''[“‘"'「《]([^”’"」》\n]{5,360})[”’"'」》]''')
_COUNT = re.compile(r"몇\s*(?:편|건|개)|논문\s*(?:의\s*)?(?:건?수|총수)|세\s*(?:줘|어|면|주)|합계|얼마나|how many", re.I)
# Only count an entire registry when every other word is a scope or a request
# for a count. Unknown subjects must go through subject-specific retrieval.
_GRAMMAR = re.compile(
    r"또는|둘 다|이상에|두 토픽|두 분야|두 곳|두 개|중복 없이|중복 제거|중복을 제외|전 기간|같은 항목|한 번만|"
    r"하나라도|하나 이상|하나만|모두에|각각에|전부에|동시에|공통으로|공통|교집합|합집합|"
    r"소장|등록|현재|전체|전체에서|합쳐서|합치면|합산하면|합계|기준|그래프|코퍼스|지식그래프|토픽|분야|"
    r"발행|발표|출판|연도|기간|관계없이|해당|속한|포함된|걸친|나온|가운데|논문|총수|건수|"
    r"알려|구해|계산해|어떻게|궁금해|얼마나|있는지|없으면|표시해|해주세요|주세요|세어|세면|세줘|"
    r"몇|편|개|합|총|건|두|둘|해|모든|모두|전부|고유|한|것|분|수|중|만|된|한|곳|점|"
    r"부터|까지|이후|이전|에서|에도|으로|만|를|을|이|가|은|는|에|로|인|의|과|와|도|"
    r"인가요|나요|야|이야|요|돼|되죠|되지|지|줘|세|어|주|라|줘요|해|줘|0|[\s.,?!·~–-]+|"
    r"\b(?:how|many|papers?|articles?|are|there|published|registered|between|in|from|the|and|to|since)\b", re.I)


def topic_mode(question, topics):
    if len(topics) < 2:
        return "union"
    if re.search(r"하나(?:에)?만\s*(?:속|포함|등록)|대칭차집합", question):
        return "exclusive"
    if re.search(r"교집합|공통(?:으로|인|된|\s*논문)|(?:모두|동시에|함께|둘 다)\s*(?:에\s*)?(?:속|포함|등록|걸)", question):
        return "intersection"
    return "union"


def matches_topics(tags, required, mode):
    if not required:
        return True
    overlap = required.intersection(tags)
    if mode == "intersection":
        return overlap == required
    if mode == "exclusive":
        return len(overlap) == 1
    return bool(overlap)


def is_count(question):
    if not _COUNT.search(question) or not re.search(r"논문|\b(?:papers?|articles?)\b", question, re.I):
        return False
    if re.search(r"등록(?:일|한\s*날)|등록된\s*시점|연도별|각각|토픽별|월별|\d+\s*월", question):
        return False
    rest = period.subject(question)
    return not _GRAMMAR.sub("", rest)


def title_key(text):
    return re.sub(r"[\W_]+", "", unicodedata.normalize("NFKC", text).casefold())


def named_papers(view, question):
    """Pin unique, quoted exact titles only. Never choose between namesakes."""
    quoted = {title_key(t) for t in _QUOTED.findall(question)}
    if not quoted:
        return []
    matches = {}
    for key, node in view["nodes"].items():
        if node["kind"] == "paper" and (name := title_key(node["label"])) in quoted:
            matches.setdefault(name, []).append(key)
    return [ids[0] for ids in matches.values() if len(ids) == 1]


def count(corpus, view, question, topics, mode, *, paper_keys=None, label=""):
    context = {"retrieval": "registry-count", "mode": view["mode"], "topic": view.get("topic"),
               "label": view["entry"].get("label", "KG"), "selected_id": None,
               "generated_at": view["metadata"].get("generated_at", ""), "filter_topics": topics,
               "topic_mode": mode, "query": question, "answer_plan": "소장 논문 수 집계"}
    required = set(topics)
    papers = {}
    for k, n in view["nodes"].items():
        if n["kind"] != "paper":
            continue
        tags = n.get("topics") or []
        if (paper_keys is not None and k not in paper_keys) or not matches_topics(tags, required, mode):
            continue
        papers[k] = n
    if period.YEAR.search(question) or period.RECENT.search(question):
        records = research._metadata(corpus.root, {n.get("slug") for n in papers.values()})
        dates = {k: records.get(n.get("slug"), ("",))[0] or research._date(n.get("date"))
                 for k, n in papers.items()}
        window = period.resolve(question, dates.values(), context)
        papers = {k: n for k, n in papers.items() if dates[k][:4] in window}
    name = label or ({"intersection": " ∩ ", "exclusive": " 중 하나만 "}.get(mode, " ∪ ")).join("#"+t for t in topics) or "전체 소장 자료"
    unique = len({works.key(n) for n in papers.values()})
    total = len(papers)
    text = f"{name}에서 등록 논문은 {total:,}편입니다."
    if re.search("고유|중복", question) or unique != total:
        text += f" 확인된 중복 판본을 묶은 고유 연구는 {unique:,}편입니다."
    text += " " + period.describe(context)
    context.update(paper_count=total, matched_count=total, unique_works=unique,
                   view_paper_count=len(view["view_nodes"].intersection(papers)), filter_label=name,
                   direct_answer=text.strip()+" [G1]")
    title = name + " · 등록 논문 집계"
    evidence = text.strip() + " 동일 등록 항목은 한 번만 집계합니다. 발행일은 서지 DB, 누락 시 논문 색인 기준입니다."
    return ([dict(id="G1", title=title, text=evidence)],
            [dict(id="G1", kind="graph", node_id=None, label=title, quote=evidence,
                  excerpt=evidence, in_scope=False)], context)


_BACKGROUND = re.compile(r"(?:비교|대조|분석|평가|연구|조사|제안|검증|적용|사용|다룬|개발|제시)(?:한|했던|하는|된)?\s*(?:논문|연구|실험|사례)(?:에서(?:는)?|의|가|는|은|를|에선|인데|인데요)")


def focus(question):
    """A comparison described as background need not request a comparison."""
    text = _QUOTED.sub(" ", question)
    tail = _BACKGROUND.split(text)[-1].strip(" ,，")
    return tail if len(tail) >= 5 else text


def comparison_as_context(question):
    tail = focus(question)
    return (bool(re.search(r"비교|대조", question)) and tail != _QUOTED.sub(" ", question).strip(" ,，")
            and not re.search(r"비교|차이|대조|공통|대비|다른\s*점", tail)
            and len(_QUOTED.findall(question)) < 2)


def section(question):
    """Pick a passage type from the request, ignoring quoted titles."""
    text = focus(question)
    # Prefer the actual ask over "model", "results", etc. in its subject.
    if re.search(r"한계|미검증|어려운|주의할|제약|취약|후속\s*(?:연구|과제)|근거가?\s*부족|"
                 r"(?:남는|남아|남은)\s*(?:문제|위험|한계|이유|과제)|"
                 r"(?:확인|측정|관측|검증|수집|구분|확보|파악|설명|일반화|평가)하지\s*못|"
                 r"(?:봐도|보아도|해석해도|단정해도|믿어도|주장해도|적용해도)\s*될|"
                 r"(?:까지|에도|도)\s*(?:일반화|적용|검증|입증)(?:됐|되|했|할|된)|"
                 r"(?:증거|근거|검증|입증).{0,15}(?:충분|부족|한정|어렵|어려)|\bcaveats?\b", text, re.I):
        return "limitation"
    if re.search(r"(?:몇\s*(?:%|점|퍼센트)|얼마)", text) and claim_evidence.metric_names(text):
        return "achievement"
    if re.search(r"(?:어떤|무슨|어느)\s*(?:실험|학습|훈련|평가|검증|측정)?\s*(?:조건|설정|환경|데이터셋)|"
                 r"(?:실험|학습|훈련|평가|검증|측정)\s*(?:조건|설정|환경)(?:은|이|을|\?)|"
                 r"(?:표본|샘플|참가자|참여자|피험자|대상자)\s*(?:수|크기|규모|.{0,8}몇)", text):
        return "how"
    if re.search(r"(?:얼마나|몇\s*(?:배|점|퍼센트|건|명)|어느\s*정도).{0,22}(?:올랐|줄[었였]|늘었|개선|향상|달성|증가|감소|높|낮)|"
                 r"(?:결과|수치|성과|성적|성능|정확도|차이)(?:가|는|를)?\s*(?:얼마|몇|어땠|어떠|뭐|어떻게\s*(?:나|바뀌|달라))", text):
        return "achievement"
    if re.search(r"(?:어떤|무슨|어느)\s*(?:형태|형식|방식|과정|정보|자료|데이터|도구|기준|절차|구조|단위|표현|설정|연산|장치|단계|원리|방법|조건|지표)|"
                 r"어떻게.{0,30}(?:만들|측정|구성|분리|나누|나눠|처리|추정|설계|탐지|검사|학습|구현|계산|정의|전달|비교|입력|조절|변환|수집|선정|평가)|"
                 r"(?:사용|이용|도입|적용|활용|처리|구성|가공|전달|선택|선정)(?:했|한\s*방식|하나)|썼(?:어|나|을)", text):
        return "how"
    if re.search(r"한계|약점|후속 과제|남긴 과제|일반화하기 어려|어려운 이유|개선 과제|후속 연구|더 검증|개선할|추가 검증|부족|제약|향후|남은 문제|취약|미해결|limitation|shortcoming|caveat"
                 r"|(?:판단|파악|추론|확인|평가)하기\s*어려|(?:주의|유의)할\s*점|검증\s*과제|주의사항|불확실", text, re.I):
        return "limitation"
    if re.search(r"성과|결과|달성|성능|보고한|얼마나 향상|findings?|results?", text, re.I):
        return "achievement"
    if re.search(r"방법|어떻게|구조|모형|모델|접근|기법|알고리즘|원리|설계|실험|기술|학습|어떤 식|수행|비교|method|approach"
                 r"|절차|프로토콜|단계별|(?:어떤|무슨|사용한)\s*(?:데이터|자료|표본|도구)|procedure|protocol", text, re.I):
        return "how"
    return ""


PASSAGE_BREAK = "\n[…]\n"

_NUMBER_REQUEST = re.compile(r"얼마|몇|수치|어느\s*정도|표본\s*(?:수|크기)|규모")
_UNIT_REQUEST = re.compile(r"몇\s*(퍼센트포인트|%p|퍼센트|%|명|건|개|회|번|배|점|시간|초|일|년)", re.I)
_SETTINGS = re.compile(r"조건|설정|환경|온도|압력|습도|상온|실내|실외|야외|대조군|실험군|"
                       r"\d\s*(?:°|℃|㎜|kPa|Hz)|condition|temperature|setting", re.I)
_PHYSICAL_UNIT = re.compile(r"(?:몇|\d)\s*(°[CF]|℃|℉|[mkM]?Pa|[mkM]?Hz|mm|cm|kg|㎜)(?![a-zA-Z])")
_DATA = re.compile(r"표본|샘플|참가자|참여자|피험자|대상자|데이터|자료|벤치마크|dataset|sample|benchmark", re.I)
_METHOD = re.compile(r"사용|활용|적용|이용|채택|썼")
_LIMIT = re.compile(r"제한|한정|국한|부족|미검증|검증되지|않|없|못했|못함|불확실|어렵|어려|편향|"
                    r"limited|insufficient|unverified|not tested", re.I)
_FUTURE = re.compile(r"추후|향후|후속|앞으로|추가\s*(?:연구|검증)|future work", re.I)
_GENERIC_TERMS = set("모델 실험 평가 성능 결과 한계 한계점 검증 방법 조건 설정 환경".split())


def _detail_ranker(ask, field):
    """Prefer a requested detail within a section. These are ranking hints only."""
    settings = _SETTINGS.search(ask)
    physical = _PHYSICAL_UNIT.search(ask)
    cues = [pattern for pattern in (_DATA, _METHOD) if field == "how" and pattern.search(ask)]
    limitation = _FUTURE if _FUTURE.search(ask) else _LIMIT
    numeric = _NUMBER_REQUEST.search(ask)
    metrics = claim_evidence.metric_names(ask) if numeric else set()
    if len(metrics) > 1:
        metrics.discard("성능")
    unit = _UNIT_REQUEST.search(ask)
    wanted = unit[1].casefold() if unit else ""
    wanted = {"퍼센트": "%", "퍼센트포인트": "%p", "번": "회"}.get(wanted, wanted)

    def score(line):
        points = sum(bool(pattern.search(line)) for pattern in cues)
        if physical and physical[1] in _PHYSICAL_UNIT.findall(line):
            points += 4
        elif settings and _SETTINGS.search(line):
            points += 2 if _PHYSICAL_UNIT.search(line) else 1
        if field == "limitation" and limitation.search(line):
            points += 2
        if not numeric or not re.search(r"\d", line):
            return points
        # A numbered bullet, a year in the bibliography or a model identifier
        # should not outrank an actual value with its metric and unit.
        prose = re.sub(r"^\d+[.)]\s+", "", line)
        best = max((1 + 3 * (fact["metric"] in metrics) + 3 * bool(wanted and fact["unit"] == wanted)
                    for fact in claim_evidence.measurements(prose)
                    if fact["unit"] or fact["metric"] and not re.fullmatch(r"(?:19|20)\d{2}", fact["value"])),
                   default=0)
        return points + best

    return score


def _sentences(text):
    for section_name, first, block in review_passages.blocks(text, legacy=True):
        for number, line in enumerate(block.splitlines(), first):
            if len(line.strip()) >= 8:
                yield section_name, number, line.strip()


def passage(text, field, limit, terms=(), known=(), *, question=""):
    """Rank complete source lines by intent and query coverage within a fixed budget."""
    if not field or limit < 1:
        return ""
    ask = focus(question)
    words = {w.casefold() for w in terms if len(w) >= 2}
    detail = _detail_ranker(ask, field) if ask else None
    ask = ask.casefold()
    bounded = {w: re.compile(r"(?<![a-z0-9])" + re.escape(w) + r"(?![a-z0-9])")
               for w in words if w.isascii() and len(w) <= 3}
    ranked = []
    for section_name, number, line in _sentences(text):
        primary = section_name == field or field == "auto"
        if not primary and section_name not in {"how", "limitation", "achievement"}:
            continue
        parts = [line] if len(line) <= limit else answer_text.sentences(line)
        for part in parts:
            if (not 8 <= len(part) <= limit or part.endswith((":", "：", "…", "..."))
                    or any(part in seen for seen in known)):
                continue
            folded = part.casefold()
            hits = [w for w in words if w in folded and (w not in bounded or bounded[w].search(folded))]
            if not primary and len(hits) < 2:
                continue
            # Keep weak matches from a title or plan behind the actual ask.
            relevance = sum(1 if not ask or (w in ask and w not in _GENERIC_TERMS) else 0.25 for w in hits)
            if detail:
                relevance += detail(part)
            # A neighbouring section may contribute a strongly relevant detail
            # but cannot displace the best line in the requested section.
            ranked.append((primary, relevance, part, number if len(parts) == 1 else None))
    if not any(row[0] for row in ranked):
        return ""
    # Retain the opening definition along with the best matching detail.
    # Identifiers copied from a title may occur in many later examples.
    opening = next(i for i, row in enumerate(ranked) if row[0])
    best = max(range(len(ranked)), key=lambda i: (ranked[i][0], ranked[i][1]))
    order = sorted(range(len(ranked)), key=lambda i: (i == best, i == opening and field != "auto",
                                                     ranked[i][1] + 3 * ranked[i][0]), reverse=True)
    chosen, seen = [], set()
    for i in order:
        part = ranked[i][2]
        cost = len(part) + (len(PASSAGE_BREAK) if chosen else 0)
        if cost <= limit and part not in seen:
            chosen.append(i)
            seen.add(part)
            limit -= cost
    chunks, previous = [], None
    for i in sorted(chosen):
        _, _, part, number = ranked[i]
        if chunks:
            contiguous = previous is not None and number == previous + 1
            chunks.append("\n" if contiguous else PASSAGE_BREAK)
        chunks.append(part)
        previous = number
    return "".join(chunks)


_BROAD_REQUEST = re.compile(
    r"전문|전체|원문|분석|종합|비교|대조|대비|차이|공통|동향|요약|정리|해설|설명|풀어\s*줘|상세|자세|장문|길게|보고서|"
    r"리스트|목록|나열|표로|표를|표\s*(?:형태|형식)|도표|그래프|차트|도식|추천|제안|의견|생각|전망|"
    r"서지|제목|저자|학술지|저널|발행|출판|연도|출처|소속|인용|DOI|arxiv\s*id|https?://|"
    r"논문들|연구들|(?:여러|모든|다수|두|세|다른|복수|각)\s*(?:[편개]의?\s*)?(?:연구|논문)|"
    r"(?:논문|연구)[은는]?\s*(?:[2-9]|[1-9]\d+|두|세)\s*[개편]|"
    r"각각|모두|함께|그리고|또한|더불어|및|동시에|둘\s*다|(?:\w+와|\w+과)\s+\S+의\s|"
    r"(?:성과|방법|한계점?|성능|수치|결과|여부|정확도)(?:와|과)|(?:얼마|무엇|뭐|알려\s*주|말해\s*주)고|"
    r"(?:며|이고|였고|됐고|했고|는지|인가|인지)\s*[,，]?\s+(?!알려|말해|궁금)|"
    r"(?:\d+|두|세|네|다섯)\s*(?:가지|개씩|편|문단|문장|단락|줄|자\b|단어|토큰)|\b(?:vs|compare|list|table)\b", re.I)


def _single_fact(question):
    """Reserve line selection for an explicit, standalone Korean factual question."""
    if not isinstance(question, str) or len(question) > 300 or len(_QUOTED.findall(question)) > 1:
        return False
    text = _QUOTED.sub(" ", question).strip()
    if (not re.search("[가-힣]", text) or re.search(r"[\r\n;；]|[?？].", text)
            or _BROAD_REQUEST.search(text) or identifier(question) or is_count(question)):
        return False
    if not re.search(r"[?？]$|(?:인지|나요|는가|됐나|했나|뭐야|알려\s*(?:줘|주세요))$", text):
        return False
    ask = focus(question)
    field = section(question)
    if len(re.findall(r"몇|얼마|무엇|뭐|어느\s*정도|어떤|어떻게|왜|언제|어디", ask)) > 1:
        return False
    # A verb in a relative clause (e.g. "재현했던 연구") is background.
    if re.search(r"(?:검증|입증|확인|재현)[을를이가은는]?\s*"
                 r"(?:여부를?|(?:됐|되었|했|이뤄졌|수행됐)(?:나|어|는가|는지|습니까|을까)?|[된한]\s*(?:거야|건가|것인가))"
                 r"(?:요|\s*알려\s*(?:줘|주세요))?[?？]?$", ask):
        return True
    if field == "limitation":
        return bool(re.search(r"한계|제약|약점|미검증|어려운\s*이유|하지\s*못|해도\s*될|봐도\s*될|"
                              r"남는\s*이유|(?:근거|증거|검증|입증).{0,15}(?:부족|어렵|어려|충분)", ask))
    return bool(re.search(r"몇\s*(?:%|퍼센트|점|배|명|개|건|회|번|초|분|시간|일|년|만|억)", ask)
                or re.search(r"(?:정확도|재현율|정밀도|F1|AUC|RMSE|MAE|평균|중앙값|표본\s*수).{0,12}얼마", ask, re.I)
                or field == "achievement" and re.search(r"얼마|몇|수치", ask))


def _review_url(url):
    match = isinstance(url, str) and re.fullmatch(r"/papers/([^/]+)/index\.html", url)
    if not match:
        return False
    slug = unquote(match[1])
    return (not slug.startswith((".", "_")) and not re.search(r"[/\\%?#\x00-\x1f]", slug)
            and quote(slug, safe="") == match[1])


_PRIMARY_REVIEW = "\n로컬 리뷰 발췌 (원문 전체가 아닌 보유 리뷰):\n"
_EXTRA_REVIEW = "\n로컬 리뷰 추가 발췌 (계획의 검색어로 찾음):\n"


def _public_lines(text):
    for _, _, block in review_passages.blocks(text, legacy=True):
        for raw in block.splitlines():
            line = re.sub(r"^(?:[-*+•]|\d+[.)])\s+", "", raw.strip()).strip()
            if (8 <= len(line) <= 700 and not line.endswith((":", "：", ",", ";"))
                    and not re.search(r"[\[\]…<>]|\.\.\.|^(?:#|제목|논문명|title\s*[:：]|로컬 리뷰 (?:추가 )?발췌)|"
                                      r"\bG\d+\b|비공개|내부용|기밀|사견", line, re.I)):
                yield line


def _selection_lines(text, excerpt, rank):
    """Alternate the original and plan-selected lines, starting with the original."""
    before, _, extra = text.partition(_EXTRA_REVIEW)
    _, marker, review = before.partition(_PRIMARY_REVIEW)
    originals = set(_public_lines(review if marker else before))
    first = dict.fromkeys(line for line in _public_lines(excerpt) if line in originals)
    added = dict.fromkeys(line for line in _public_lines(extra) if line not in first)
    if len(first) + len(added) > 8:
        # Rank only lines whose provenance was verified above. Keep each
        # channel represented even if one contains many similar sentences.
        first = sorted(first, key=rank, reverse=True)
        added = sorted(added, key=rank, reverse=True)
    for pair in zip_longest(first, added):
        yield from (line for line in pair if line)


def review_selection(question, sources, citations):
    """Offer verbatim review lines only. A model can select IDs, never compose a quote."""
    if not _single_fact(question):
        return None
    by_id = {s["id"]: s for s in sources if isinstance(s.get("id"), str)}
    if len(by_id) != len(sources):
        return None
    counts = Counter(c.get("id") for c in citations)
    # A quoted paper is a hard constraint. Never substitute a better-ranked neighbour.
    quoted = re.findall(r"""[“‘"'「《]([^”’"」》\n]+)[”’"'」》]""", question)
    if quoted:
        wanted = title_key(quoted[0])
        citations = [c for c in citations if c.get("kind") == "paper"
                     and isinstance(c.get("label"), str) and title_key(c["label"]) == wanted]
        if not wanted or len(quoted) != 1 or len(citations) != 1:
            return None
    passages, papers = {}, set()
    result = {"question": question, "passages": passages}
    remaining = 12000 - len(json.dumps(result, ensure_ascii=False))
    rank = _detail_ranker(focus(question), section(question))
    for c in citations:
        sid, title, url, excerpt = (c.get(k) for k in ("id", "label", "url", "excerpt"))
        if (c.get("kind") != "paper" or not isinstance(sid, str) or not re.fullmatch(r"G[1-9][0-9]*", sid)
                or counts[sid] != 1 or not _review_url(url) or url in papers
                or not isinstance(title, str) or not title.strip() or excerpt is not None and not isinstance(excerpt, str)):
            continue
        source = by_id.get(sid, {})
        text = source.get("text")
        if not isinstance(text, str) or source.get("title", title) != title:
            continue
        number = 0
        for line in _selection_lines(text, excerpt or "", rank):
            if title_key(line) == title_key(title):
                continue
            key = f"{sid}:L{number + 1}"
            item = {"source_id": sid, "quote": line, "title": title}
            cost = len(json.dumps({key: item}, ensure_ascii=False))
            if cost > remaining:
                continue
            passages[key] = item
            papers.add(url)
            remaining -= cost
            number += 1
            if number == 8:
                break
        if len(papers) == 10:
            break
    return result if passages else None


_DOI = re.compile(r"(?<!\w)10\.\d{4,9}/[-a-zA-Z0-9.:_()/+]+")


def scope_text(question):
    """Years within a title or identifier are not publication filters."""
    return _DOI.sub(" ", _QUOTED.sub(" ", question))


def identifier(question):
    m = _DOI.search(question)
    return m.group().rstrip(".,:").casefold() if m else ""


def exact_lookup(corpus, view, question, named, context):
    """Use an exact, confirmed identifier in either direction. No fuzzy DOI inference."""
    text = _QUOTED.sub(" ", question)
    if len(_QUOTED.findall(question)) + len(_DOI.findall(text)) != 1:
        return
    if not re.search(r"\bdoi|디지털 객체 식별자|doi\.org", text, re.I):
        return
    doi = identifier(text)
    if doi:
        if not re.search(r"제목|어떤 논문|title|논문명", text, re.I):
            return
        matches = [k for k,n in view["nodes"].items() if n["kind"] == "paper"
                   and str(n.get("doi", "")).casefold() == doi]
    else:
        matches = named
    if (len(matches) != 1 or section(text) or
            re.search(r"함께|비교|요약|분석|저자|설명|표로|인용한|초록|연도|학술지|저널|출판사|키워드|DOI(?:와|랑|도\s)|그리고|및\b", text, re.I)):
        return
    key = matches[0]
    n = view["nodes"][key]
    if n.get("doi_status") != "verified" or not n.get("doi"):
        return
    _, url = corpus._review_path(n)
    line = n.get("doi_evidence", {}).get("line")
    source = "text.md" + (f" {line}행" if line else " 표제부")
    answer = f'{n["label"]} · https://doi.org/{n["doi"]}'
    ctx = dict(context, retrieval="doi-lookup", matched_count=1, retrieved_nodes=1,
               answer_plan="원문으로 확인한 DOI와 논문 제목 대조", direct_answer=answer+" [G1]")
    return ([dict(id="G1", title=n["label"], text=answer+" · "+source)],
            [dict(id="G1", node_id=key, label=n["label"], kind="paper", url=url,
                  in_scope=key in view["view_nodes"], date=n.get("date",""), quote=answer,
                  excerpt=answer+" · "+source, evidence_path=source)], ctx)
