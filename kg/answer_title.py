"""Local, scope-aware titles shared by the report preview and both document formats."""
from __future__ import annotations

import re
import unicodedata

if __package__:
    from . import landscape, period, scope_context
else:
    import landscape, period, scope_context


_FIELDS = {
    "소재": "소재", "화학": "화학",
    "재료와 화학 설계": "소재·화학", "분자와 생명과학": "분자·생명과학",
    "기상과 지구과학": "기상·지구과학", "물리계와 수치 해석": "물리·수치해석",
    "과학 연구 자동화": "과학 연구 자동화", "의료와 뇌과학": "의료·뇌과학",
    "수학적 발견과 증명": "수학·증명",
}
_AXES = {"한계": "한계", "접근": "접근법", "검증": "검증 방식", "목표": "목표",
         "실험 조건": "실험 조건", "방법": "방법", "성과": "성과", "결과": "결과"}
_VENUE = re.compile(r"(?<![a-z])(" + "|".join(landscape.VENUES) + r")(?![a-z])[-_ ]*((?:19|20)\d{2})?", re.I)
_PRIVATE = re.compile(r"[@/\\<>={}\[\]]|(?:www|pdf|html?|md|txt|hwpx|docx)\b|비밀번호|비밀|기밀|password|token|api.?key", re.I)


def _label(text):
    """Keep short noun labels only. File paths, commands and links are not subjects."""
    text = " ".join(unicodedata.normalize("NFC", text).split())
    if (re.fullmatch(r"[\w·+ –-]{1,32}", text) and not _PRIVATE.search(text)
            and not re.search(r"해줘|해봐|주세요|정리해|비교해|알려|설명해|부탁|한정|[가-힣](?:다|요)$", text)):
        return text
    return ""


def _period(context, question):
    topics = " ".join(context.get("filter_topics", ()))
    meeting = _VENUE.search(topics) or _VENUE.search(question)
    years = context.get("filter_years", ())
    if context.get("retrieval") == "year-contrast":
        years = sorted(context.get("year_counts", ()))
    if meeting:
        name = next(v for v in landscape.VENUES if v.lower() == meeting[1].lower())
        year = meeting[2] or (str(years[0]) if len(years) == 1 else "")
        label = f"{name} {year}".strip()
        if cutoff := context.get("cutoff_year"):
            if str(cutoff) == year:
                return label + " 전후"
            return f"{label}과 {cutoff - 1}년까지의"
        return label
    if years:
        if len(years) >= 3 and int(years[-1]) - int(years[0]) == len(years) - 1:
            return f"{years[0]}~{years[-1]}년"
        if len(years) <= 4:
            return "·".join(map(str, years)) + "년"
    return ""


def _subject(text):
    """Extract just a short subject before the research task, never whole turns."""
    text = period.subject(re.sub(r"#[\w+.-]+", " ", scope_context.reset(text))).strip()
    text = re.sub(r"^(?:이번에는|이번엔|그럼|그\s*중|다시|이제|앞선|같은 조건에서|에서)\s*", "", text)
    text = _VENUE.sub(" ", text).strip()
    text = re.sub(r"^(?:(?:내가|제가|예전에|전에|본|읽었던|읽은|발표된|게재된|출판된|논문인데|요즘|새로운|주요)[ ,]+)+", "", text)
    text = re.sub(r"(?:을|를)\s*(생성|검증|설계|예측|분석|발굴|개발|추정|탐색)(?:하는|하려면|하기 위한)\s*(?:어떤)?",
                  r" \1 ", text)
    text = re.sub(r"(?:AI|인공지능)가\s*", "AI 기반 ", text)
    match = re.match(
        r"(.{1,32}?)(?:에서의|에서|의|에 대한|에 관한|을|를|은|는|만)?\s*"
        r"(?:연구|논문|분야|동향|현황|흐름|차이|비교|방법|한계|결과|성과|정리|설명|분석|시사점|알려)", text)
    if not match:
        return ""
    noun = match[1].strip()
    if re.search(r"첨부|기준|방금|위에서|개인|내부|공개|파일|경로|^(?:이|그|두|세|각|위)$|"
                 r"^(?:논문|연구|어떤|무엇|앞서|비중|전체|관련|분야|내용|해당|이전|이제|나의|저의|아직)|"
                 r"(?:했던|하려면|어떤|해준|사용한|발표된|하는|하고|해서)$", noun):
        return ""
    return _label(noun)


def make(question, context, *, history=(), citations=()):
    """Use the resolved selection over any old subjects. Never use an assistant answer."""
    question = unicodedata.normalize("NFC", question).strip()
    route = context.get("retrieval")
    prefix = _period(context, question)
    axis = context.get("comparison_axis") or question
    focus = next((v for k, v in _AXES.items() if k in axis), "")
    subject = ""
    if context.get("filter_label") == "앞선 답변의 인용 논문":
        papers = [c["label"] for c in citations if c.get("kind") == "paper" and c.get("label")]
        subject = (_label(papers[0]) if len(papers) == 1 else "") or "선택 논문"
    elif fields := context.get("selected_fields"):
        labels = [_FIELDS.get(f, _label(f)) for f in fields]
        subject = ("·".join(labels) if all(labels) and len(labels) <= 3 else "주요") + " 분야 AI"
    elif route in {"topic-contrast", "year-contrast"}:
        subject = "AI for Science"
    elif context.get("comparison_names") or route in {"contrast", "transfer"}:
        names = context.get("comparison_names") or context.get("evidence_groups", {})
        sides = [_label(name.split(" · ")[-1]) for name in names]
        if len(sides) == 2 and all(sides):
            subject = "·".join(sides)
    else:
        root = context.get("map_root", "")
        subject = _label(root) or _subject(question)
        if not subject and context.get("continued_scope") and scope_context.reset(question) == question:
            for turn in reversed(history):
                if turn.get("role") != "user":
                    continue
                prior = turn["content"]
                subject = _subject(prior)
                if subject or not scope_context.continues(prior) or scope_context.reset(prior) != prior:
                    break
    if org := _label(context.get("institution") or ""):
        subject = subject if org in subject else f"{org} {subject}".strip()
    if not subject and (topics := context.get("filter_topics")):
        names = {"ai4s": "AI for Science", "scisci": "과학계량학", "ai4s+scisci": "AI for Science·과학계량학"}
        subject = "·".join(names.get(t, _label(t)) for t in topics if not _VENUE.search(t))
    if not subject and landscape.SCIENCE.search(question):
        subject = "AI for Science"

    if route == "registry-count":
        ending = "논문 현황"
    elif route == "paper-recall":
        ending = "관련 논문 검토"
    elif route == "transfer":
        ending = "연구 방법의 적용 가능성"
    elif context.get("emerging"):
        prefix = prefix.removesuffix(" 전후")
        ending = "신규 세부 연구 사례"
    elif focus:
        ending = "연구 " + focus
        if route in {"topic-contrast", "year-contrast", "paper-comparison", "contrast"}:
            ending += " 비교"
    elif context.get("field_pairs") or re.search(r"변화|발전|달라|추이", axis):
        ending = "연구의 변화"
    elif route in {"topic-contrast", "year-contrast"}:
        ending = "연구 분야별 분포 비교"
    elif route == "ranking":
        ending = "기관별 연구 실적"
    elif route == "opportunities":
        ending = "연구 기회와 과제"
    elif route in {"paper-comparison", "contrast"} or re.search(r"비교|차이|대조", question):
        ending = "연구 비교"
    elif route == "research-landscape" or re.search(r"동향|흐름", question):
        ending = "연구 동향"
    elif re.search(r"논문\s*수|편수|몇\s*편", question):
        ending = "논문 현황"
    else:
        ending = "연구 분석"
    # Drop an overlong label rather than clipping the title or its noun ending.
    for parts in ((prefix, subject, ending), (subject, ending), (prefix, ending), (ending,)):
        title = " ".join(filter(None, parts))
        if len(title) <= 48:
            return title


def for_result(question, result):
    """The application freezes the resolved title once the evidence has been selected."""
    title = result["presentation"].get("report_title")
    return title or make(question, result.get("context", {}), citations=result.get("citations", ()))
