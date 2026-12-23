"""Resolve explicit topic mentions without changing the graph currently on screen."""
from __future__ import annotations

from collections import Counter, defaultdict
if __package__:
    from . import concepts, period, query_intent
else:
    import concepts
    import period
    import query_intent

import difflib
import re

_URL = r"(?:https?://|www\.)[^\s<>]+"
_MENTION = re.compile(_URL + r"|(?<![\w@#./])#([\w+-]+)", re.I)
_PARTICLE = (r"(?:에서는|에서만|에서도|에서의|에는|에서|에선|에만|으로|에도|보다|와의|과의|"
             r"와는|과는|이랑|랑|하고|에|의|을|를|은|는|과|와|만|이|가|중)")
_SUFFIX = re.compile(_PARTICLE + "$")
BARE_TOPIC = re.compile(_URL + r"|(?<![\w@#./-])(ai4s-neur(?:ips|ups|tips)\d{4})(?=" + _PARTICLE + r"?(?:\s|$))", re.I)


def _parts(question, catalog):
    """Keep the text between mentions so 'A without B' retains its direction."""
    names = {t["id"].casefold(): t["id"] for t in catalog}
    question = BARE_TOPIC.sub(lambda m: "#"+m[1] if m[1] else m[0], question)
    parts, mentions, start = [], [], 0
    for match in _MENTION.finditer(question):
        if match[1] is None:  # URL fragments are document addresses, not topic selectors.
            continue
        token = match[1].casefold()
        if token not in names:
            token = _SUFFIX.sub("", token)
        if token not in names:
            token = re.sub(r"^ai4s-neur(?:ups|tips)(?=\d{4}$|$)", "ai4s-neurips", token)
        options = [names[token]] if token in names else [
            names[key] for key in names if re.fullmatch(re.escape(token)+r"(?:19|20)\d\d", key)]
        if len(options) != 1:
            choices = options or [names[k] for k in difflib.get_close_matches(token, names, n=3)]
            hint = " / ".join("#"+v for v in choices) or "# 버튼에서 토픽을 선택해 주세요."
            raise ValueError(f"#{match[1]}에 해당하는 토픽을 하나로 정할 수 없습니다. {hint}")
        parts.append(question[start:match.start()])
        mentions.append(options[0])
        start = match.end()
    parts.append(question[start:])
    return parts, mentions


def resolve(question, catalog):
    parts, mentions = _parts(question, catalog)
    topics = list(dict.fromkeys(mentions))
    clean = " ".join(parts).strip()
    if re.search(r"(?<!\S)#", clean):
        raise ValueError("# 뒤에 토픽 이름을 입력해 주세요.")
    if topics and not re.search(r"\w", clean) and not (len(topics) == 2 and clean in {"-", "−", "∖"}):
        raise ValueError("토픽과 함께 질문을 입력해 주세요.")
    return re.sub(r"[ \t]+"," ",clean) if topics else clean, topics


# Only membership language next to a topic changes which papers are eligible.
# For instance, “#A #B에서 워크숍 제외” filters a track, not the whole second topic.
_EXCLUDE_AFTER = re.compile(
    r"^\s*(?:에는|에서|에|을|를|은|는)?\s*(?:"
    r"(?:속하|포함되|등록되|수록되|들어가|해당하)지\s*않(?:는|은)|"
    r"(?:포함|등록|수록)이?\s*안\s*된|없는|"
    r"(?:논문(?:들)?을?\s*)?(?:빼고|뺀|제외(?:한|하고|해서|해|함)?)(?![가-힣]))")
_EXCLUDE_BEFORE = re.compile(r"\b(?:except|excluding|minus|but not(?: in)?|not in|without)\s*$", re.I)
_INCLUDE_AFTER = re.compile(
    r"^\s*(?:(?:에서만|에서는|에서|에는|에만|에|의|중|가운데)(?=\s|$))?\s*"
    r"(?:있지만|있는|속한|포함된)?")
_CONTRAST = re.compile(r"비교|차이|대비|대조|(?<![가-힣])달라|달랐|다른\s*점|다르|구분되|비해|"
                       r"\b(?:vs|versus|compar(?:e|ing|ison)|contrast|differ(?:s|ences?)?)\b", re.I)
_KEEP_OVERLAP = re.compile(
    r"(?:겹치는|겹친|중복(?:된|되는)?|공통)(?:\s*(?:논문|자료|연구|항목)들?)?[을를도은는]?\s*"
    r"(?:포함|유지|허용|남겨|그대로|제거하지|빼지)|"
    r"\b(?:include|including|keep|retain)\s+(?:the\s+)?(?:overlap\w*|duplicates?)\b", re.I)
_PAST = re.compile(r"""(?:과거|이전|예전|기존|종전|선행)[”’'"]?\s*(?:의\s*)?(?:논문|연구|소장|수록|자료|문헌|발표|성과|작업)|"""
                   r"(?:과거|예전|이전)(?:의)?\s+(?:(?!성능|점수|수치|실적|결과)[\w+.-]+\s+){1,4}(?:논문|연구|방법|문헌)|"
                   r"""(?:과거|이전|예전)[”’'"]?(?:와|과|에|\s*(?:대비|비교|[?.!？。]?\s*$))|"""
                   r"\b(?:prior|previous|past|older|earlier|historical)\s+(?:papers|work|research|studies|literature)\b", re.I)
_CUTOFF = re.compile(r"(" + period.YEAR.pattern + r")\s*년?\s*(이전|까지)|"
                     r"\b(before|through|up to)\s+(" + period.YEAR.pattern + r")", re.I)
_FOCUS_YEAR = re.compile(r"(" + period.YEAR.pattern + r")\s*년(?:\s*(?:이후|부터))?(?:에는|에|의|도)?(?=\s|[,.)]|$)")


def asks_comparison(text):
    return bool(_CONTRAST.search(text) and not re.search(r"(?:비교|대조)\s*(?:하지|없이|말고)", text))


def _comparison(parts, mentions, clean, text):
    """Bind dates to individual topics before applying global publication filters."""
    past = bool(_PAST.search(_CUTOFF.sub(" ", text)))
    intent = dict(kind="compare", past=past, cutoff=None, query=clean)
    if period.RECENT.search(text):
        return intent
    # A leading "2024년까지 #A와 #B" constrains the whole question.
    upper = _CUTOFF.search(text)
    if upper and (upper[0] in parts[0] or clean.count(upper[0]) != 1):
        return intent
    if not (past or upper):
        return intent
    years = period.YEAR.findall(text)
    dated = [(i, m[0]) for i, t in enumerate(mentions) if (m := re.search(period.YEAR.pattern + "$", t))]
    if len(dated) == 1 and len(years) == 1 + int(bool(upper)):
        i, year = dated[0]
        clause = parts[i+1]
        focus = _FOCUS_YEAR.search(clause)
        if (focus and focus[1] == year and focus[0] in query_intent.scope_text(clause)
                and (not upper or upper[0] not in clause)):
            intent["focus_year"] = int(year)
            parts[i+1] = clause[:focus.start()] + clause[focus.end():]
            intent["query"] = re.sub(r"[ \t]+", " ", " ".join(parts)).strip()
    if upper and len(years) == 1 + ("focus_year" in intent):
        inclusive = (upper[2] or upper[3]).lower() in ("까지", "through", "up to")
        intent.update(past=True, cutoff=int(upper[1] or upper[4]) + int(inclusive),
                      query=intent["query"].replace(upper[0], "과거", 1))
    return intent


def scope_intent(question, catalog, topics):
    """Resolve requested set operations before comparing actual graph memberships."""
    if len(topics) != 2:
        return None
    parts, mentions = _parts(question, catalog)
    clean = re.sub(r"[ \t]+", " ", " ".join(parts)).strip()
    text = query_intent.scope_text(re.sub(_URL, " ", clean))
    if (set(mentions) != set(topics) or query_intent.topic_mode(text, topics) != "union"
            or _KEEP_OVERLAP.search(text)
            or re.search(r"합집합|교집합|합쳐|(?:비교|대조|제외)\s*(?:하지|없이|말고)|"
                         r"빼지\s*말|하지\s*말|(?:do not|don't)\s+(?:compare|exclude)|"
                         r"\b(?:union|intersection|symmetric difference)\b", text, re.I)):
        return None
    excluded = set()
    for i, name in enumerate(mentions):
        after = _EXCLUDE_AFTER.match(parts[i+1])
        before = _EXCLUDE_BEFORE.search(parts[i]) or (i and re.fullmatch(r"\s*[-−∖]\s*", parts[i]))
        if after or before:
            excluded.add(name)
            if after:
                parts[i+1] = parts[i+1][after.end():]
            if before:
                parts[i] = parts[i][:before.start()]
    if len(excluded) == 1:
        omit = excluded.pop()
        for i, name in enumerate(mentions):
            if name != omit:
                parts[i+1] = _INCLUDE_AFTER.sub("", parts[i+1])
        query = re.sub(r"\(\s*\)", " ", " ".join(parts))
        query = re.sub(r"^\s*(?:나머지\s*)?(?:의\s+)?", "", query)
        return dict(kind="difference", include=next(t for t in topics if t != omit), exclude=omit,
                    query=" ".join(query.split()) or "논문 수")
    if (excluded or not asks_comparison(text) or query_intent.comparison_as_context(text)
            or re.search(r"(?:비교|대조)(?:한|하는|했던)\s*(?:논문|연구|실험|사례)", text)
            or len(query_intent._QUOTED.findall(clean)) >= 2 or query_intent.identifier(clean)):
        return None
    return _comparison(parts, mentions, clean, text)


def general_survey(question):
    """Only supply an implied field for topic-wide requests. Preserve narrower subjects."""
    # Only apply the AI4S default to generic requests. A named problem such as
    # 강화학습 must not be silently replaced by an overview of every science domain.
    generic = ("토픽","분야","최근","주요","전체","어떤","어떻게","무슨","연구","논문","흐름","동향","현황",
               "전반","주제","세부","진행","있는","대한","대해","정리","분석","요약","종합","분류","묶",
               "알려","보여","살펴","간략","간단","짧게","자세","상세","해","주세","에서","안에서",
               "각각","되었","됐","해주세요","overview","survey","trend","summarize")
    return all(word.startswith(generic) or re.fullmatch(r"(19|20)\d\d년?",word)
               for word in re.findall(r"[\w+-]{2,}",question.lower()))


def restrict(view, topics, paper_members, haystack, *, paper_keys=None):
    """Project the union of the tagged papers and their own bibliographic context.

    Keep archival IDs. Never walk from an author or institution back to other papers,
    and never use an author's affiliation from another publication.
    """
    allowed = set(topics)
    nodes = view["nodes"]
    papers = {k for k,n in nodes.items() if n["kind"] == "paper" and allowed.intersection(n.get("topics", ()))}
    keep = papers | {k for k,n in nodes.items() if n.get("topic") in allowed
                     and n["kind"] in {"topic","category","subcategory"}}
    if paper_keys is not None:
        papers = set(paper_keys)
        keep = set(papers)
    todo = list(papers)
    while todo:
        key = todo.pop()
        for edge in view["adjacent"].get(key, ()):
            other = edge["target"]
            if (edge["source"] == key and other not in keep and
                    edge["relation"] in {"authored","affiliated_with","part_of","located_in",*concepts.RELATIONS.values(),
                                         "classified_in","category","subcategory"} and
                    (nodes[other]["kind"] in {"author","institution","institution_parent","country",*concepts.RELATIONS}
                     or paper_keys is not None and nodes[other]["kind"] in {"topic","category","subcategory"})):
                keep.add(other)
                todo.append(other)
    scoped = {k: n for k,n in nodes.items() if k in keep}
    for key in (papers if paper_keys is None else ()):
        node = nodes[key]
        scoped[key] = {**node, "topics":[v for v in node["topics"] if v in allowed],
                       "classifications":{k:v for k,v in node.get("classifications",{}).items() if k in allowed}}
    edges = [e for e in view["edges"] if e["source"] in keep and e["target"] in keep
             and e["relation"] != "author_affiliated_with"
             and (not allowed or not e.get("topics") or allowed.intersection(e["topics"]))]
    adjacent = defaultdict(list)
    for edge in edges:
        adjacent[edge["source"]].append(edge)
        if edge["target"] != edge["source"]:
            adjacent[edge["target"]].append(edge)
    shown = view["view_nodes"] & keep
    shown_edges = [e for e in view["view_edges"] if e["source"] in shown and e["target"] in shown
                   and e["relation"] != "author_affiliated_with"
             and (not allowed or not e.get("topics") or allowed.intersection(e["topics"]))]
    return dict(view, nodes=scoped, edges=edges, adjacent=adjacent, paper_members=paper_members(scoped,edges),
                counts=Counter(n["kind"] for n in scoped.values()),
                searchable={k:haystack(n) for k,n in scoped.items()}, view_nodes=shown, view_edges=shown_edges,
                view_paper_members=paper_members(scoped,shown_edges),
                view_counts=Counter(scoped[k]["kind"] for k in shown))
