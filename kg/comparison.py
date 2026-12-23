"""Resolve two paper titles independently, then compare their KG neighborhoods and local reviews."""
from __future__ import annotations

import re
import unicodedata
from collections import defaultdict

if __package__:
    from . import research, affiliations, query_intent, institutions, period, review_passages
else:
    import research, affiliations, query_intent, institutions, period, review_passages

_INTENT = re.compile(r"관계|연관|연결|비교|차이|공통|유사|다른\s*점|다르|달라|달랐|공유|후속|\b(?:vs|versus|compare|relationship|differences?|similarities|between)\b", re.I)
_SEPARATOR = re.compile(r"(?:와|과|이랑|랑|하고)(?=\s|[A-Z])|\s+(?:vs\.?|versus|and|with|및|대)\s+|\s*[,，&]\s*", re.I)
_END = re.compile(r"\s*(?:두\s*논문|논문|서로|사이|간|어떤|무슨|어떻게|무엇|뭐|얼마나|연구|직접|주요|공통|관계|연관|연결|비교|차이|유사|다른\s*점|다르|달라|달랐|공유|후속)(?:\s|[가-힣?!.]|$)")
_VERSION = re.compile(r" (?:v(?:ersion)? ?\d+|[2-9]\d*|ii|iii|iv)\b")
_SECONDARY = re.compile(r"\b(?:evaluating|evaluation of|assessment of|audit of|benchmarking|replicating|critique of|review of|comment on|revisiting|reproduction of|limitations of|extension of)\b")
_SECONDARY_SUBTITLE = re.compile(r"^(?:an? |the )?(?:independent |critical |external )?(?:critique|replication|reproduction|reassessment|follow up|reevaluation|independent evaluation)\b")
_QUALIFIED = re.compile(r"(.{2,100}?)의\s+(.{2,250})")
_QUOTED = re.compile(r'["“‘「《]([^"”’」》]+)["”’」》]')
_KINDS = {"method":"방법", "dataset":"데이터셋", "limitation":"한계", "author": "저자", "institution": "소속 기관", "paper": "관련 논문",
          "subcategory": "세부 분류", "category": "분류", "topic": "주제"}


def _names(question):
    text = unicodedata.normalize("NFKC", question.strip())
    text = re.sub(r"(?:비교\s*[/·]\s*대조|대조\s*[/·]\s*비교|대조 분석)", "비교", text)
    if not _INTENT.search(text):
        return None
    text = re.sub(r"^.*?\b(?:between|compare)\s+|^(?:두\s*논문|논문|비교\s*[:：])\s*", "", text, flags=re.I)
    quoted = list(_QUOTED.finditer(text))
    if len(quoted) == 2:
        first, second = quoted
        prefixes = [text[:first.start()], _SEPARATOR.split(text[first.end():second.start()], maxsplit=1)[-1]]
        return [f"{prefix.strip()} {match[1]}" if prefix.strip().endswith("의") else match[1]
                for prefix, match in zip(prefixes, quoted)]
    parts = _SEPARATOR.split(text, maxsplit=1)
    if len(parts) != 2:
        return None
    left, right = parts
    right = _END.split(right.strip(), maxsplit=1)[0].strip().rstrip("?.!")
    return [re.sub(r"(?:라는 논문| 논문|의|은|는|를|을|가)$", "", s.strip()).strip() for s in (left, right)]


def _owner_keys(directory, owner, selected):
    """Accept shorthand only for a unique institution. Never match arbitrary substrings."""
    name = research._norm(owner)
    name = research.ALIASES.get(name, name)
    if name not in directory.by_name and len(name) >= 3:
        longer = [name + " " + suffix for suffix in ("ai", "lab", "labs", "inc", "llc", "corp", "ltd")
                  if name + " " + suffix in directory.by_name]
        if len(longer) > 1:
            return set()
        if longer:
            name = longer[0]
    resolved = directory.resolve(name, selected, set(), named_only=True)
    return set(resolved[1]) if resolved and not resolved[2].strip() else set()


def _affiliated(directory, key, owners):
    for edge in directory.view["adjacent"].get(key, ()):
        if edge["relation"] != "affiliated_with" or not affiliations.confirmed(edge, strict=True):
            continue
        other = edge["target"] if edge["source"] == key else edge["source"]
        if other in owners or (other in directory.identity and any(
                directory.identity[owner] in directory.roots(other) for owner in owners)):
            return True
    return False


def _resolve(name, nodes, selected, *, directory=None, owners=None):
    """An exact title or system name is stronger than a passing title mention. Never match review prose."""
    term = research._norm(name)
    if owners is None and term in {"이", "이 논문", "선택한", "선택한 논문"} and selected and nodes[selected]["kind"] == "paper":
        return [selected]
    if not 2 <= len(term) <= 500 or term in {"논문", "연구", "ai", "논문들", "the", "paper", "연구들"}:
        return []
    pattern = re.compile(r"\b" + r" ?".join(map(re.escape, term.split())) + r"\b")
    acronym = re.fullmatch(r"[A-Z][A-Z0-9-]{1,11}", name)
    matches = {}
    for key, node in nodes.items():
        if node["kind"] != "paper":
            continue
        title = research._norm(node["label"])
        match = pattern.search(title)
        if not match and " " not in term and len(term) <= 60:
            # A name like ScientistTwo may also be printed as two words.
            if term not in title.replace(" ", ""):
                continue
            match = re.search(r"\b" + r" ?".join(map(re.escape, term)) + r"\b", title)
        if not match:
            continue
        heading, _, subtitle = node["label"].partition(":")
        prefix = re.sub(r"^(?:the|an|a) ", "", research._norm(heading))
        if match.span() == (0, len(title)):
            strength = 5
        elif (prefix.replace(" ", "") == term.replace(" ", "") or
              (acronym and f"({name})" in heading)):
            strength = 4
        elif match.end() == len(title) and len(term) >= 3 and (
                re.search(r"\b(?:with|using|via|introducing|towards?) (?:an? |the )?$", title[:match.start()])
                or (owners is not None and " " in term)):
            strength = 3
        else:
            # An incidental mention (e.g. a field at the start of a title) is not a named system.
            continue
        if strength < 5 and (_VERSION.match(title[match.end():]) or _SECONDARY.search(title[:match.start()])
                             or _SECONDARY_SUBTITLE.match(research._norm(subtitle))):
            continue
        if owners is not None and not _affiliated(directory, key, owners):
            continue
        # A DOI can disambiguate a trailing abbreviated mention, not two identically named systems.
        matches[key] = (strength, key == selected, strength == 3 and bool(node.get("doi")))
    if not matches:
        return []
    best = max(matches.values())
    return [key for key, score in matches.items() if score == best]


def _neighbors(view, key):
    result = defaultdict(list)
    for edge in view["adjacent"].get(key, ()):
        other = edge["target"] if edge["source"] == key else edge["source"]
        if other != key:
            result[other].append(edge)
    return result


def _weak_affiliation(edges):
    return not any(affiliations.confirmed(e, strict=True) for e in edges)


def _connections(view, pair, context):
    left, right = pair
    a, b = (_neighbors(view, key) for key in pair)
    nodes = view["nodes"]
    direct = [{"source": e["source"], "target": e["target"],
               "label": (f"참고문헌 {e.get('reference_number', '')} · {e.get('doi', '')}" if e["relation"] == "cites"
                         else e.get("relation_label") or e["relation"])} for e in a.get(right, ())]
    common, uncertain = [], []
    order = list(_KINDS)
    for key in a.keys() & b.keys():
        node = nodes[key]
        kind = node["kind"]
        if kind == "institution" and (_weak_affiliation(a[key]) or _weak_affiliation(b[key])):
            uncertain.append(node["label"])
            continue
        common.append({"node_id": key, "kind": kind, "label": node["label"][:200], "topic": node.get("topic"),
                       "in_scope": key in view["view_nodes"]})
    common.sort(key=lambda n: (order.index(n["kind"]) if n["kind"] in order else len(order), n["label"], n["node_id"]))
    context.update(shared_nodes=common[:40], shared_count=len(common), unconfirmed_institutions=sorted(uncertain),
                   raw_shared_count=len(common) + len(uncertain), direct_edges=direct)
    if direct:
        links = [("첫째 → 둘째" if e["source"] == left else "둘째 → 첫째") + " (" + e["label"] + ")" for e in direct]
        connection = "KG의 직접 연결은 " + ", ".join(links) + "입니다."
    else:
        connection = "현재 KG에 두 논문을 직접 잇는 관계는 없습니다."
    if common:
        names = [f"{_KINDS.get(n['kind'], n['kind'])} ‘{n['label']}’" for n in common[:8]]
        connection += f" 확인된 공통 노드 {len(common)}개" + (" 중 일부는 " if len(common) > 8 else "는 ") + ", ".join(names) + "입니다."
    else:
        connection += " 확인된 공통 노드도 없습니다."
    if uncertain:
        connection += " 소속 근거가 불충분해 제외한 기관 후보는 " + ", ".join(sorted(uncertain)[:4]) + "입니다."
    if view.get("metadata", {}).get("citation_edges"):
        relation = [{(edge["source"], edge["target"]) for edge in view["adjacent"].get(k, ())
                     if edge["relation"] == "cites"} for k in pair]
        shared_refs = set.intersection(*[{b for a, b in group if a == k} for group, k in zip(relation, pair)])
        shared_citers = set.intersection(*[{a for a, b in group if b == k} for group, k in zip(relation, pair)])
        context.update(shared_references=sorted(shared_refs), co_citing_papers=sorted(shared_citers))
        return (connection + f" 검증된 내부 공통 참고문헌 {len(shared_refs)}편, 두 논문을 함께 인용한 논문 {len(shared_citers)}편."
                " 참고문헌 수집 범위가 제한되어 연결이 없어도 미인용으로 단정할 수 없습니다.")
    return connection + " 이 KG에는 인용 정보가 없어 직접 인용이나 후속 연구 여부는 판단할 수 없습니다."


def _passages(text):
    """Pick verbatim review paragraphs. Never take front matter, related links, or figure captions."""
    first = {}
    for section, _, block in review_passages.blocks(text, legacy=True):
        if block.strip():
            first.setdefault(section, block.strip()[:1300])
    return list(first.values())[:7]


def retrieve(corpus, view, question, selected, context, max_chars):
    names = _names(question)
    scope = query_intent.scope_text(question)
    if not names or not all(names) or period.YEAR.search(scope) or period.RECENT.search(scope):
        return None
    nodes = view["nodes"]
    quoted = set(_QUOTED.findall(unicodedata.normalize("NFKC", question)))
    parts = [None if name in quoted else _QUALIFIED.fullmatch(name) for name in names]
    directory = institutions.Directory(view) if any(parts) else None
    choices, evidence = [], []
    for position, name, part in zip(("첫째", "둘째"), names, parts):
        if part:
            owners = _owner_keys(directory, part[1], selected)
            choices.append(_resolve(part[2], nodes, selected, directory=directory, owners=owners) if owners else [])
            if owners:
                institution = directory.label(directory.identity[min(owners)])
                evidence.append(f"{position} 논문의 소속 근거는 {institution} 또는 그 산하 기관입니다.")
        else:
            choices.append(_resolve(name, nodes, selected))
    if not any(choices) and not re.search(r"\b(?:vs|versus)\b", question, re.I):
        if not any(part and _resolve(part[2], nodes, selected) for part in parts):
            return None
    if directory:
        context["qualified_comparison"] = True
    context.update(retrieval="paper-comparison", retrieved_nodes=0)
    for name, part, candidates in zip(names, parts, choices):
        if part and not candidates:
            context["comparison_error"] = (f"‘{name}’의 기관과 원논문을 함께 확인하지 못했습니다. "
                                           "소속 기관의 정식 명칭과 국가 또는 ROR ID, 논문 제목을 지정해 주세요.")
            return [], [], context
        if len(candidates) != 1:
            titles = " / ".join(nodes[k]["label"][:160] for k in candidates[:3])
            context["comparison_error"] = (f"‘{name}’에 맞는 논문이 여러 편입니다. 제목을 지정해 주세요. {titles}" if titles
                                           else f"‘{name}’에 해당하는 논문을 KG에서 찾지 못했습니다. 논문 제목을 확인해 주세요.")
            return [], [], context
    pair = [choices[0][0], choices[1][0]]
    if pair[0] == pair[1]:
        context["comparison_error"] = "두 이름이 같은 논문에 연결됩니다. 서로 다른 두 논문 제목을 지정해 주세요."
        return [], [], context
    context.update(paper_ids=pair, retrieved_nodes=2, comparison_names=names)
    graph = _connections(view, pair, context)
    titles = [" ".join(nodes[k]["label"].split())[:350] for k in pair]
    detail = "\n".join([f"첫째 · {titles[0]}", f"둘째 · {titles[1]}", *evidence, graph])
    sources = [{"id": "G1", "title": "KG 공통 노드와 직접 연결", "text": detail}]
    citations = [{"id": "G1", "kind": "graph", "node_id": None, "label": sources[0]["title"], "in_scope": True}]
    records = research._metadata(corpus.root, {nodes[k].get("slug") for k in pair})
    budget = (max_chars - len(detail) - 1200) // 2
    for i, key in enumerate(pair):
        node = nodes[key]
        review, url = corpus._review(node, [], raw=True)
        chunks = _passages(review)
        focused = query_intent.passage(review, query_intent.section(question) or "how", min(2200, budget))
        if focused and chunks and focused not in "\n\n".join(chunks):
            chunks.append(focused)
        if not chunks or budget < 1:
            context["comparison_error"] = f"‘{titles[i]}’의 로컬 리뷰 본문을 확인할 수 없어 두 논문의 내용 비교를 생략했습니다."
            return sources[:1], citations[:1], context
        date, venue, kind = records.get(node.get("slug"), ("", "", ""))
        reference = " · ".join(filter(None, (date or node.get("date"), titles[i],
                                           venue or ("프리프린트" if kind == "preprint" else ""))))[:500]
        sid = f"G{i+2}"
        sources.append({"id": sid, "title": reference, "text": "\n\n".join(chunks)[:budget]})
        citations.append({"id": sid, "kind": "paper", "node_id": key, "label": reference, "url": url,
                          "in_scope": key in view["view_nodes"]})
    return sources, citations, context


def prompt(sources):
    groups = []
    blocks = [sources[0]["text"]]
    for src in sources[1:]:
        extracts = {f"{src['id']}.{i}": part for i, part in enumerate(src["text"].split("\n\n"), 1)}
        groups.append(extracts)
        blocks.append(src["title"] + "\n" + "\n".join(f"[{k}] {v}" for k, v in extracts.items()))
    props = {"left": {"type": "string", "enum": list(groups[0])},
             "right": {"type": "string", "enum": list(groups[1])}}
    props.update({key: {"type": "string", "minLength": 1} for key in ("heading", "first", "second", "synthesis")})
    row = {"type": "object", "properties": props, "required": list(props), "additionalProperties": False}
    schema = {"type": "object", "properties": {
        "status": {"type": "string", "enum": ["completed", "insufficient-data"]},
        "claims": {"type": "array", "items": row}}, "required": ["status", "claims"], "additionalProperties": False}
    return schema, "\n\n".join(blocks), groups


def instructions(tokens):
    length = ("짧은 세 문장으로 한 단락만 작성하세요." if tokens is not None and tokens < 1500 else
              "분량을 따로 요청하지 않으면 4~5단락의 비교 글을 작성하세요. 각 단락은 60~90어절 정도로 씁니다.")
    return (
        "두 논문의 로컬 리뷰를 근거로 질문에 직접 답하는 한국어 비교 글을 작성하세요. " + length +
        "첫 단락은 각 연구의 출발 조건을 리뷰에서 찾아, 누가 무엇을 입력하는지와 그 이후 어떤 일을 수행하는지 "
        "구체적으로 명시하세요. 사람이 문제를 제시하고 시스템이 그 과제를 자율 수행하는 경우, "
        "반드시 사람이 문제를 주었다는 조건을 적고 문제 설정까지 자동화했다고 쓰지 마세요. "
        "이 조건이 확인되지 않는 논문은 목표만 쓰세요. 두 논문을 따로 요약하지 말고, "
        "연구 질문, 방법과 사람의 역할, 산출물, 검증 방식, 한계를 같은 기준으로 문단마다 나란히 비교하세요. "
        "평가 과제가 다르면 수치로 우열을 단정하지 마세요. 마지막에는 두 접근의 관계를 종합하세요. "
        "KG 연결과 공통 노드는 서버가 별도로 표시합니다. 공동 노드나 시기만으로 직접 인용, 공동 개발, "
        "계승 관계를 추측하지 마세요. 인용 여부와 KG 집계는 본문에 쓰지 마세요. "
        "각 단락에 heading(핵심 차이를 보여주는 소제목), first(첫째 연구의 접근과 사례), second(둘째 연구의 접근과 사례), "
        "synthesis(두 방식의 차이가 독자에게 왜 중요한지), left(첫 리뷰의 근거 ID), right(둘째 리뷰의 근거 ID)를 쓰세요. "
        "각 본문 필드는 한두 개의 짧고 완전한 한국어 문장으로 끝내세요. first와 second의 첫 문장은 "
        "표에 나란히 표시하므로 같은 기준에 대한 답을 각각 40자 안팎으로 먼저 밝히고, 세부 설명은 뒤에 쓰세요. "
        "첫째, 둘째 같은 대명사 대신 시스템 이름을 쓰고 전문 용어는 우리말로 풀어 쓰세요. "
        "연구자가 실험으로 검증한 것과 시스템이 제안한 것을 구분하세요. "
        "평가 수치는 근거와 대상 범위를 분명히 밝히고, 세부 실험 절차와 약품 목록은 생략하세요. "
        "실험에 사용한 모형과 결과로 관측한 현상을 혼동하지 마세요. 단정할 수 없는 세부 사항은 생략하세요. "
        "각각 해당 단락을 가장 잘 뒷받침하는 발췌문 ID를 고르세요. 인용 표시는 본문에 쓰지 마세요."
    )


def cited(data, sources):
    """Both references are mandatory. Restore exact passages for validation in the parent process."""
    _, _, (left, right) = prompt(sources)
    claims = []
    for row in data["claims"]:
        heading = row["heading"].strip().strip("*")
        parts = [row[k].strip() for k in ("first", "second", "synthesis")]
        text = " ".join(parts)
        if not heading or not all(parts) or re.search(r"\[G\d+(?:\.\d+)?\]", heading + text):
            raise ValueError("invalid comparison paragraph")
        claims.append({"text": f"**{heading}**\n{text}", "source_id": "G2", "quote": left[row["left"]],
                       "other_quote": right[row["right"]], "columns": [heading, *parts[:2]]})
    return {"status": data["status"], "claims": claims}
