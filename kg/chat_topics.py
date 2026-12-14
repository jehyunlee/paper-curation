"""Resolve explicit topic mentions without changing the graph currently on screen."""
from __future__ import annotations

from collections import Counter, defaultdict
if __package__:
    from . import concepts
else:
    import concepts

import difflib
import re

_URL = r"(?:https?://|www\.)[^\s<>]+"
_MENTION = re.compile(_URL + r"|(?<![\w@#./])#([\w+-]+)", re.I)
_SUFFIX = re.compile(r"(?:에서는|에서|으로|에도|에|의|을|를|은|는|과|와|만)$")
BARE_TOPIC = re.compile(_URL + r"|(?<![\w@#./-])(ai4s-neur(?:ips|ups|tips)\d{4})(?=(?:에서는|에서|의|은|는)?(?:\s|$))", re.I)


def resolve(question, catalog):
    names = {t["id"].casefold(): t["id"] for t in catalog}
    topics = []

    def parse(match):
        if match[1] is None:  # URL fragments are document addresses, not topic selectors.
            return match[0]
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
        if options[0] not in topics:
            topics.append(options[0])
        return " "

    clean = _MENTION.sub(parse, BARE_TOPIC.sub(lambda m: "#"+m[1] if m[1] else m[0], question)).strip()
    if re.search(r"(?<!\S)#", clean):
        raise ValueError("# 뒤에 토픽 이름을 입력해 주세요.")
    if topics and not re.search(r"\w", clean):
        raise ValueError("토픽과 함께 질문을 입력해 주세요.")
    return re.sub(r"[ \t]+"," ",clean) if topics else clean, topics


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
