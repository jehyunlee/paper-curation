"""Resolve user constraints once, before routing, ranking or model planning."""
from dataclasses import dataclass, field
from itertools import zip_longest
import re
import unicodedata

if __package__:
    from . import chat_topics, emergence, period, query_intent, research, scope_context, topic_contrast
else:
    import chat_topics, emergence, period, query_intent, research, scope_context, topic_contrast


@dataclass
class Resolution:
    question: str
    topics: list
    mode: str
    note: str = ""
    label: str = ""
    groups: dict = field(default_factory=dict)
    dates: dict = field(default_factory=dict)
    cutoff: int | None = None
    contrast: str = ""
    external_period: bool = False
    web_query: str = ""
    content_comparison: bool = False
    continuation: bool = False
    fields: tuple = ()
    paper_refs: tuple = ()
    axis: str = ""
    screened: dict = field(default_factory=dict, repr=False)
    within_comparison: bool = False

    def explain(self, text):
        self.note = " ".join(filter(None, (self.note, text)))


_PERIOD = re.compile(rf"(?:{period.RANGE.pattern})|(?:{period.RECENT.pattern})|"
                     rf"(?:{period.YEAR.pattern})\s*년?\s*(?:부터|이후|이전|까지)?", re.I)


def _parse(text, view):
    catalog = view["catalog_topics"]
    question, topics = chat_topics.resolve(text, catalog)
    terms = query_intent.scope_text(question)
    if not topics and re.search(r"(?:현재|이|선택한)\s*(?:토픽|분야)", terms):
        if view["mode"] != "topic" or not view["topic"]:
            raise ValueError("토픽 화면을 선택하거나 질문에 #토픽을 지정해 주세요.")
        topics = [view["topic"]]
    return (Resolution(question, topics, query_intent.topic_mode(terms, topics), web_query=question),
            chat_topics.scope_intent(text, catalog, topics))


def _updated_period(root, view, prior, periods, operation, target):
    """Resolve relative windows before combining them with explicit years."""
    if operation == "all":
        return []
    if operation == "set" or not periods:
        if operation == "remove":
            raise ValueError("제외할 연도를 정하려면 먼저 검색 기간을 지정해 주세요.")
        return [target]
    original = " ".join(periods)
    dates = []
    if re.search(r"최근|최신|부터|이후|이전|까지|last|past|recent|latest", original + target, re.I):
        topics = set(prior.topics)
        slugs = {node["slug"]: node.get("date") for node in view["nodes"].values()
                 if node.get("kind") == "paper" and node.get("slug") and query_intent.matches_topics(
                     node.get("topics") or [], topics, prior.mode)}
        records = research._metadata(root, set(slugs))
        dates = [records.get(slug, ("",))[0] or research._date(raw) for slug, raw in slugs.items()]
    old = set(period.resolve(original, dates, {}) or ())
    change = set(period.resolve(target, dates, {}) or ())
    years = old | change if operation == "add" else old - change
    if not years:
        raise ValueError("남는 연도가 없습니다. 다른 기간이나 전체 기간을 지정해 주세요.")
    return [year + "년" for year in sorted(years)]


def _interpret(raw, history, view, root, *, inherited=False, files=()):
    """Walk back only through explicit follow-ups. Never inherit an assistant claim."""
    reset = scope_context.reset(raw)
    if reset != raw:
        raw, history = reset or raw, []
    text, note, previous = scope_context.normalize(raw, history)
    change = scope_context.edit(text, _PERIOD) if history else None
    if change:
        previous = next((turn["content"] for turn in reversed(history) if turn["role"] == "user"), "")
    result, intent = _parse(change[2] if change and previous else text, view)
    result.explain(note)
    # A scope edit after a content-only turn needs the original comparison,
    # including its separate baseline date and any attached-list requirement.
    content = _content_turn(raw, history, files) if inherited else None
    if content:
        prior, intent = _interpret(content[0], content[1], view, root, inherited=True, files=files)
        if ((intent and intent["kind"] == "compare") or topic_contrast.year_scope(prior.question)) and _same_meeting(content[2], prior.topics):
            _apply_axis(prior, *content[2:], files=files)
            return prior, intent
        if not previous:
            return result, None
    elif not previous or result.topics:
        return result, intent
    else:
        index = max(i for i, turn in enumerate(history) if turn["role"] == "user")
        prior, intent = _interpret(previous, history[:index], view, root, inherited=True, files=files)
    result.continuation = True
    result.topics = prior.topics
    result.fields, result.axis = prior.fields, prior.axis
    prior_query = intent["query"] if intent else prior.question
    dates = [m[0].strip() for m in _PERIOD.finditer(query_intent.scope_text(prior_query))]
    ask_without_date = period.subject(prior_query).strip() if dates else prior_query
    if intent and "첨부" in prior_query and topic_contrast._SCIENCE_CATEGORY.search(prior_query):
        intent["science_filter"] = True
    if change:
        operation, target, ask = change
        # Reuse the previous task only for a scope-only instruction. Never put
        # the old question, topic list or assistant text in a fresh web query.
        result.web_query = text if not target.startswith("#") else ask
        if target.startswith("#"):
            _, [tag] = chat_topics.resolve(target + " 범위", view["catalog_topics"])
            if operation == "remove":
                if tag not in prior.topics or len(prior.topics) == 1:
                    raise ValueError("앞서 선택한 토픽 중 일부만 제외할 수 있습니다. 검색할 토픽을 지정해 주세요.")
                result.topics = [name for name in prior.topics if name != tag]
            elif operation == "add":
                result.topics = list(dict.fromkeys([*prior.topics, tag]))
            else:
                result.topics = [tag]
            if result.topics != prior.topics:
                intent = None
                prior.mode = "union"
                ask_without_date = re.sub(r"교집합|합집합|대칭차집합", "", ask_without_date).strip()
        else:
            dates = _updated_period(root, view, prior, dates, operation, target)
            if operation == "all":
                result.explain("연도 제한을 해제합니다.")
                if intent and intent["kind"] == "compare":
                    intent.update(past=False, cutoff=None)
                    intent.pop("focus_year", None)
        if not ask:
            result.question = ask_without_date
            if result.axis:
                result.question += f" {result.axis} 중심으로 설명해 주세요."
    elif (pivot := scope_context.pivot(result.question)) and not query_intent.is_count(prior_query):
        subject = scope_context.subject(ask_without_date)
        if subject:
            result.question = f"{subject} {pivot[0]}"
    terms = query_intent.scope_text(result.question)
    explicit = query_intent.topic_mode(terms, result.topics)
    if explicit != "union" or re.search(r"합집합|합쳐", terms):
        result.mode, intent = explicit, None
    else:
        result.mode = prior.mode
    if not _PERIOD.search(terms) and dates:
        result.question = " ".join([*dates, result.question])
    if result.topics or dates:
        scope = ", ".join("#" + t for t in result.topics)
        result.explain(f"앞선 질문의 {scope} 범위를 이어서 검색합니다." if scope else "앞서 지정한 기간을 이어서 검색합니다.")
        periods = [m[0].strip() for m in _PERIOD.finditer(query_intent.scope_text(result.question))]
        if periods:
            result.explain("이번 검색 기간은 " + ", ".join(periods) + "입니다.")
    if intent:
        intent["query"] = result.question
        if intent["kind"] == "compare":
            # Asking about a subset of an earlier comparison does not itself
            # require evidence from both sides.
            intent["filter_only"] = not (chat_topics.asks_comparison(terms)
                                          or re.search(r"두\s*(?:집단|그룹|토픽)", raw))
            if change and change[0] == "set" and not change[2]:
                intent["filter_only"] = True
    return result, intent


def _attachment_period(result):
    # "Compare #event2026 with the pre-2025 papers in this attachment" does
    # not restrict the event to pre-2025. Ordinary file-backed queries do filter.
    if len(result.topics) != 1:
        return False
    terms = query_intent.scope_text(result.question)
    year = re.search(r"((?:19|20)\d{2})$", result.topics[0])
    before = re.search(r"((?:19|20)\d{2})\s*년?\s*(이전|까지)", terms)
    return bool(year and before and len(period.YEAR.findall(terms)) == 1
                and int(before[1]) + int(before[2] == "까지") <= int(year[1])
                and re.search(r"비교|차이|대비|다르|다른|달라", terms))


_INSTEAD = re.compile(r"(?:비중|비율|분포|편수|논문\s*수|수치|숫자|통계)(?:을|를|이|가|은|는)?\s*"
                      r"(?:보다(?:는)?|대신|말고|아니라|빼고|제외하고)")
_BY_FIELD = re.compile(r"(?:세부\s*|하위\s*)?(?:분야|영역|주제|도메인|분류|카테고리)\s*별|각\s*(?:연구\s*)?분야")
_PROGRESS = re.compile(r"발전|진전|진보|변천|발달|바뀌|바뀐|달라진")
_SHIFT = re.compile(r"변화|변했|변한|변하|달라졌")
_CONTENT = re.compile(r"내용상?|방법론?|접근법?|검증|실험|평가|방식|결과|발견|성과|한계|목표|정성적|질적|"
                      r"연구\s*(?:질문|대상|했|를\s*했)")
# These constraints require their own retrieval or are incompatible with a
# two-cohort comparison. Remove the *rejected* count axis before checking.
_OTHER_TASK = re.compile(
    r"[#@]|논문\s*(?:의\s*)?(?:수|목록)|편수|비중|비율|분포|몇\s*(?:편|건|개)|추천|"
    r"(?:출판|발표|발행|등록)\s*연도|(?:전체|모든|전)\s*(?:기간|연도)|"
    r"(?:국가|기관|저자|연구자|학회|연도)\s*별|원문|웹\s*검색|인용\s*수|"
    r"(?:비교|대조|변화|차이|내용|방법|분야별)(?:은|는|을|를|도)?\s*"
    r"(?:하지\s*(?:말|마|않)|안\s*해|말고|없이|빼고|제외|아니라)")
_NEW_SUBJECT = re.compile(
    r"[a-zA-Z]|[「『《“]|(?:관련|에\s*관한|에\s*대한|주제로|대상으로|한정|국한)|"
    r"(?:대학|연구소|연구원|교수|기관|연구자|학자|기업|정책|기술|산업|프로젝트|질환|예측|모델|알고리즘)")
_SHOW_SHARES = re.compile(r"(?:그럼|다시|이번엔|이제|\s)*(?:비중|비율|분포)(?:\s*표)?"
                           r"(?:도|를|을|다시|보여|줘|주세요|정리해|\s|[.?!])*")
_CONTENT_NOTE = "앞선 비교의 두 집단을 유지하고 연구 분야별 내용을 대조합니다."
_AXIS = re.compile(r"한계|방법론?|접근법?|실험\s*조건|검증(?:\s*방식)?|성과|결과|목표")

# A conference edition can refer to a boundary already established by the
# comparison. Recognize it separately from a request to change the date range.
_MEETING = re.compile(r"(?<![a-z0-9#@])(?:" + "|".join(
    f"(?P<{name}>{pattern})" for name, pattern in topic_contrast.landscape.VENUES.items()
) + r")(?:[\s_-]*((?:19|20)\d{2})년?)?(?![a-z0-9])", re.I)


def _same_meeting(text, topics):
    editions = {edition for tag in topics if (edition := topic_contrast.meeting(tag))}
    for mention in _MEETING.finditer(text):
        venue = next(name for name, value in mention.groupdict().items() if value)
        year = mention.groups()[-1]
        if not any(name == venue and (not year or int(year) == y) for name, y in editions):
            return False
    return True


def _apply_axis(prior, text, change, shares, *, files=()):
    if shares:
        prior.fields, prior.axis = (), ""
        return
    if change:
        selected = topic_contrast.edit_categories(prior.fields, change, files[0]) if len(files) == 1 else None
        prior.fields = selected or topic_contrast.field_comparison.apply_fields(prior.fields, change)
    if emergence.requested(text):
        prior.axis = emergence.AXIS
    elif axis := _AXIS.search(text):
        prior.axis = axis[0]
    elif _PROGRESS.search(text):
        prior.axis = "연구의 발전"
    elif _SHIFT.search(text):
        prior.axis = "연구 내용의 변화"
    elif not change:
        prior.axis = ""


def _content_request(text):
    """Recognize an axis switch independently of the user's wording and style."""
    grouped = _BY_FIELD.search(text) or _INSTEAD.search(text)
    shift = _SHIFT.search(text)
    content = _CONTENT.search(text)
    if not (emergence.requested(text) or _PROGRESS.search(text)
            or (content and (grouped or shift or chat_topics.asks_comparison(text)))
            or (grouped and shift)):
        return False
    # A positive cue is not enough when a new subject is specified. Reuse the
    # graph's scientific subject inventory. Explicit edits of a known category
    # are handled separately by field_change and can still narrow the scope.
    subject = topic_contrast.landscape.SCIENCE.sub(" ", text)
    return not (_NEW_SUBJECT.search(subject) or query_intent.identifier(subject)
                or any(pattern.search(subject) for _, _, pattern in topic_contrast.landscape.PATTERNS)
                or any(re.search(pattern, subject) for pattern in topic_contrast.field_comparison._FIELDS.values()))


_MORE_REFERENCES = re.compile(
    r"(?:(?:그럼|그러면|이번에는|이번엔|관련|인용한|더|많은)\s*)*(?:레퍼런스|참고\s*문헌|근거\s*논문|인용\s*논문)"
    r"(?:을|를|도|와|과|좀|더|많이|풍부하게|늘려|보강|추가|포함|넣어|자세하게|자세히|상세하게|"
    r"상세히|구체적으로|알려|보여|비교|설명|정리|하고|해서|해|줘|주세요|[\s.,?!])+")


def switch_subject(text):
    """An explicit shift to another research subject retains the cohorts, not the old field."""
    return (re.match(r"^\s*(?:이번에는|이번엔|다음으로)[,\s]+", text)
            and chat_topics.asks_comparison(text)
            and any(pattern.search(text) for _, _, pattern in topic_contrast.landscape.PATTERNS))


def _content_turn(raw, history, files=()):
    # Accept re-entry of the original question and follow-up in one message.
    original, separator, tail = raw.partition("\n\n")
    if not separator and not history:
        return None
    if scope_context.reset(raw) != raw:
        return None
    text, _, _ = scope_context.normalize(tail if separator else raw, history)
    # Remove only the meeting token for intent detection, then verify every
    # mention against the resolved comparison before inheriting its scope.
    intent_text = _MEETING.sub(" ", text).strip()
    shares = _SHOW_SHARES.fullmatch(intent_text)
    requested = _INSTEAD.sub(" ", intent_text)
    if (_PERIOD.search(intent_text) or scope_context.reset(text) != text or scope_context._RESET.search(text)
            or (not shares and _OTHER_TASK.search(requested))
            or ("찾아" in requested and not emergence.requested(requested))):
        return None
    categories = topic_contrast.named_categories(requested, files)
    change = topic_contrast.field_comparison.field_change(requested, categories)
    if not change and _MORE_REFERENCES.fullmatch(intent_text):
        change = "keep", ()
    elif not change and switch_subject(intent_text):
        change = "all", ()
    if not (change or shares or _content_request(intent_text)):
        return None
    if not separator:
        index = next((i for i in reversed(range(len(history))) if history[i]["role"] == "user"), None)
        if index is None:
            return None
        original, history = history[index]["content"], history[:index]
    return original, history, text, change, shares


def _content_followup(root, view, raw, history, files, confirmed=None):
    turn = _content_turn(raw, history, files)
    if not turn:
        return None
    original, history, text, change, shares = turn
    # Re-entering two questions explicitly chooses a new starting point.
    prior = confirmed if confirmed and "\n\n" not in raw else resolve(root, view, original, history, files)
    if not _same_meeting(text, prior.topics):
        return None
    if prior.content_comparison:
        _apply_axis(prior, text, change, shares, files=files)
        if shares:
            prior.content_comparison = False
            prior.question, prior.web_query = prior.contrast, text
            if not prior.groups:
                prior.contrast = ""  # A plain year comparison has no two-topic expression.
            prior.note = prior.note.removesuffix(_CONTENT_NOTE).strip()
            return prior
        prior.question = prior.web_query = text
        if prior.axis and not (_AXIS.search(text) or _PROGRESS.search(text) or _SHIFT.search(text)
                               or emergence.requested(text)):
            prior.question += f" {prior.axis} 중심으로 설명해 주세요."
        return prior
    if shares:
        if prior is confirmed:
            prior.continuation = True
            prior.web_query = text
            return prior
        return None
    if prior.contrast:
        if "첨부" in prior.contrast:
            attached = topic_contrast._attached_scope(prior.contrast, prior.topics, files)
            if not attached and (len(files) != 1 or not topic_contrast.science_links(files[0])):
                raise ValueError("앞선 비교에 사용한 Natural/Applied Science 목록을 확인할 수 없습니다. "
                                 "해당 학회의 목록 파일을 다시 첨부해 주세요.")
            if not attached:
                return None
            (focus, _, _, _), _, listed = attached
            prior.groups[focus] = {k for k in prior.groups[focus]
                                   if unicodedata.normalize("NFC", view["nodes"][k].get("slug") or "") in listed}
            if not prior.groups[focus]:
                raise ValueError(f"첨부 목록에 #{focus}의 논문이 없습니다. 앞서 사용한 목록 파일을 다시 첨부해 주세요.")
        elif files or not topic_contrast._scope(prior.contrast, prior.topics):
            return None
    else:
        years = topic_contrast.year_scope(prior.question)
        if files or not years or prior.mode != "union":
            return None
        prior.contrast = prior.question
        scope = " ".join("#" + topic for topic in prior.topics)
        prior.explain(f"앞서 비교한 {scope + ' ' if scope else ''}{years[0]}년과 {years[1]}년의 자료를 사용합니다.")
    prior.content_comparison = prior.continuation = True
    _apply_axis(prior, text, change, shares, files=files)
    prior.question = prior.web_query = text
    prior.explain(_CONTENT_NOTE)
    return prior


def _within_comparison(raw, history, confirmed):
    """An axis change with an extra subject still searches the two screened sets.

    Field-by-field synthesis would lose that subject. A new whole-graph search
    would lose the earlier selection. Keep both sides through planner refinement.
    """
    if not confirmed or len(confirmed.screened) != 2 or "\n\n" in raw:
        return None
    text, _, _ = scope_context.normalize(raw, history)
    terms = _MEETING.sub(" ", text)
    if (not _INSTEAD.search(terms) or not _same_meeting(text, confirmed.topics)
            or scope_context.reset(raw) != raw or scope_context._RESET.search(raw)
            or _PERIOD.search(terms) or re.search(r"[#@]|새\s*주제|전체\s*(?:기간|연도)", terms)
            or scope_context.edit(text, _PERIOD)):
        return None
    return _search_selection(text, confirmed)


def subject_in_field(confirmed):
    """A named field is a filter, not the entire question when a topic is also supplied."""
    if not (confirmed.content_comparison and len(confirmed.screened) == 2):
        return None
    if _MORE_REFERENCES.fullmatch(confirmed.web_query) or switch_subject(confirmed.web_query):
        return _search_selection(confirmed.question, confirmed)
    if not confirmed.fields:
        return None
    subject = topic_contrast.landscape.SCIENCE.sub(" ", _MEETING.sub(" ", confirmed.question))
    for field_name in confirmed.fields:
        for name in field_name.split(" 내 "):
            subject = subject.replace(name, " ")
            if aliases := topic_contrast.field_comparison._FIELDS.get(name):
                subject = re.sub(aliases, " ", subject, flags=re.I)
    if (any(pattern.search(subject) for _, _, pattern in topic_contrast.landscape.PATTERNS)
            or re.search(r"예측|모델\s*구조|알고리즘|데이터셋", subject)):
        return _search_selection(confirmed.question, confirmed)
    return None


def _search_selection(text, confirmed):
    groups = dict(confirmed.screened)
    note = "앞선 비교에서 선별한 " + ", ".join(
        f"#{tag} {len(ids):,}편" for tag, ids in groups.items()) + " 안에서 이번 질문의 근거를 찾습니다."
    if confirmed.fields:
        note += " 선택한 분야는 " + ", ".join(confirmed.fields) + "입니다."
    if confirmed.cutoff:
        note += f" 과거 자료는 {confirmed.cutoff - 1}년까지입니다."
    # A request for additional references is not itself a report subject.
    more = _MORE_REFERENCES.fullmatch(confirmed.web_query)
    return Resolution(text, list(groups), "compare", note=note, groups=groups, cutoff=confirmed.cutoff,
                      fields=confirmed.fields if more else (), axis=confirmed.axis if more else "",
                      web_query=text, external_period=True, continuation=True, within_comparison=True)


def resolve(root, view, raw, history, files=(), *, confirmed=None):
    followup = _content_followup(root, view, raw, history, files, confirmed)
    if followup:
        return followup
    if restricted := _within_comparison(raw, history, confirmed):
        return restricted
    result, intent = _interpret(raw, history, view, root, files=files)
    if not intent:
        if files and _attachment_period(result):
            result.external_period = True
            result.explain(f"과거 기간은 비교 자료에만 적용하고 KG에서는 #{result.topics[0]} 전체를 검색합니다.")
        return result
    papers = {k: n for k, n in view["nodes"].items() if n["kind"] == "paper"
              and any(t in n.get("topics", ()) for t in result.topics)}
    members = {t: {k for k, n in papers.items() if t in n["topics"]} for t in result.topics}
    if intent["kind"] == "difference":
        include, exclude = intent["include"], intent["exclude"]
        result.mode = "difference"
        result.label = f"#{include} − #{exclude}"
        result.explain(f"#{include}에서 #{exclude}에도 속한 논문을 제외합니다.")
        result.groups = {include: members[include] - members[exclude]}
        result.question = intent["query"]
        return result

    left, right = result.topics
    # A catalogue label or a larger count is not evidence of containment.
    subset = next((a for a, b in ((left, right), (right, left))
                   if members[a] and members[a] < members[b]), None)
    focus = subset
    result.mode = "subset" if intent.get("filter_only") else "compare"
    if intent["past"]:
        records = research._metadata(root, {n.get("slug") for n in papers.values()})
        result.dates = {k: records.get(n.get("slug"), ("",))[0] or research._date(n.get("date"))
                        for k, n in papers.items()}
        years = {k: int(date[:4]) for k, date in result.dates.items() if period.YEAR.fullmatch(date[:4])}
        anchors = {}
        for tag, ids in members.items():
            suffix = re.search(r"(?<!\d)((?:19|20)\d{2})$", tag)
            if edition := topic_contrast.meeting(tag):
                anchors[tag] = edition[1]
            elif suffix and any(years.get(k) == int(suffix[1]) for k in ids):
                anchors[tag] = int(suffix[1])
        if len(anchors) == 1:
            focus = next(iter(anchors))
        if not focus and len(anchors) < 2:
            raise ValueError("‘과거’와 비교할 기준을 확인할 수 없습니다. 기준 토픽과 연도를 지정해 주세요.")
    if not focus:
        result.groups = members
        result.label = f"#{left} ↔ #{right}"
        result.explain(f"#{left}, #{right}의 소속을 각각 유지합니다. 양쪽에 속한 논문은 공통 자료로 표시합니다.")
        return result
    archive = right if focus == left else left
    current = members[focus]
    operator = "↔" if result.mode == "compare" else "∪"
    result.label = f"#{focus} {operator} (#{archive} − #{focus})"
    if intent["past"]:
        anchor = intent.get("focus_year") or anchors.get(focus)
        if anchor is None:
            known = {years.get(k) for k in current}
            if len(known) == 1:
                anchor = known.pop()
        cutoff = intent["cutoff"] or anchor
        if not cutoff:
            raise ValueError("‘과거’의 기준 연도를 하나로 정할 수 없습니다. 비교할 자료의 마지막 연도를 지정해 주세요.")
        result.cutoff = cutoff
        if result.mode == "compare":
            result.contrast = result.question if files else intent["query"]
        result.question = intent["query"]
        if anchor:
            current = {k for k in current if k in years and years[k] >= anchor}
            result.explain(f"#{focus}({anchor}년부터)와 #{archive}({cutoff-1}년까지)를 대상으로 합니다.")
        else:
            result.explain(f"#{archive}의 비교 자료는 {cutoff-1}년까지입니다.")
        result.explain("기간을 적용할 때 연도 미상 자료는 뺍니다.")
    elif result.mode == "compare":
        result.explain(f"#{focus} 전체를 #{archive}의 나머지 자료와 비교합니다.")
    result.explain(f"#{archive}에서 #{focus} 전체와 동일 연구의 다른 판본을 제외합니다.")
    baseline, _ = topic_contrast.baseline(papers, members[focus], result.dates, result.cutoff)
    if intent.get("science_filter") or ("첨부" in result.question and topic_contrast._SCIENCE_CATEGORY.search(result.question)):
        listed = topic_contrast.science_links(files[0]) if len(files) == 1 else None
        if listed:
            current = {k for k in current if unicodedata.normalize("NFC", papers[k].get("slug") or "") in listed}
            result.explain(f"#{focus} 자료는 첨부 목록의 Natural/Applied Science로 한정합니다.")
        if intent.get("science_filter") and (not listed or not current):
            raise ValueError("앞선 비교에 사용한 Natural/Applied Science 목록 파일을 다시 첨부해 주세요.")
    result.groups = {focus: current, archive: set(baseline)}
    return result


_GENERAL_TERMS = re.compile(
    r"vs|versus|compare|comparison|differences?|past|earlier|과거|기존|예전|이전|선행|서로|둘은|어느|어떤|"
    r"발표|수록|게재|출판|발행|등록|등장|소장|논문|자료|연구|학회|나온|에서|papers?|studies|research|"
    r"비교.*|대비|대조|차이.*|다른.*|다르.*|달라.*|내용|흐름|동향|분야|전반.*|특징|성과|있지|점이", re.I)


def balanced(chosen, ranked, cohorts, skipped, limit, terms):
    """Interleave ranked papers to avoid losing the smaller side to the text budget."""
    pools = {}
    if all(_GENERAL_TERMS.fullmatch(term) for term in terms):
        # With no subject keywords, the two populations are the query. Supply
        # examples from each even if no title happens to contain "vs" or "비교".
        ranked = [*ranked, *sorted(cohorts)]
    for key in dict.fromkeys([*chosen, *ranked]):
        if key in cohorts and key not in skipped:
            pools.setdefault(cohorts[key], []).append(key)
    ordered = [key for pair in zip_longest(*pools.values()) for key in pair if key is not None]
    return (ordered + [k for k in chosen if k not in cohorts])[:limit]
