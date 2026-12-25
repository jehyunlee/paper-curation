"""Derive tables and diagrams only from the cited portion of a chat result."""
from __future__ import annotations

import re
from datetime import date

if __package__:
    from .answer_text import notes
    from . import claim_evidence
else:
    from answer_text import notes
    import claim_evidence

GUIDANCE = """
답변에 표와 도식을 함께 표시합니다. 비교·목록·수치에는 항목별로 claim을 분리하세요.
시간순 설명은 문단 첫머리에 근거에 있는 연도 또는 날짜와 핵심 사건을 적으세요.
인과가 명시된 경우에만 text 첫 줄에 '원인 → 결과'를 쓰고 다음 줄에서 설명하세요.
양 끝 명칭은 quote에 나온 그대로 쓰고, 인과 표현과 원인·결과가 모두 들어간 짧은 원문을 quote로 고르세요.
상관·연관·동시 등장은 인과가 아닙니다. 병렬 개념은 첫 줄에 '개념 A — 개념 B'로 짝지으세요.
두 대상의 대비는 첫 줄에 '비교축 | 왼쪽 대상 | 오른쪽 대상', 다음 줄에 '왼쪽 내용 | 오른쪽 내용'을 쓰세요.
마크다운 표(머리행과 |---| 구분선)는 쓰지 마세요. 여러 대상을 같은 기준으로 비교할 때는 대상마다 claim 하나를 쓰고
첫 줄에 대상과 요지를, 다음 줄부터 '기준: 내용'을 한 줄씩 쓰세요.
HTML, SVG, 코드 블록은 쓰지 마세요. 각 claim은 해당 근거 하나가 뒷받침해야 합니다.
"""
_DATE = re.compile(r"(?<!\d)((?:19|20)\d{2})(?:[-./년]\s*(\d{1,2})(?:[-./월]\s*(\d{1,2}))?)?(?!\d)")
_CAUSE = re.compile(r"유발|초래|야기|촉진|때문에|영향을\s*미|로\s*인해|으로써|증가시|감소시|"
                    r"\b(?:causes?|caused|leads? to|led to|induces?|induced|results? in|triggered|triggers|drives?)\b", re.I)
_NEGATIVE = re.compile(r"않|아니|미확인|없|불분명|가설|추정|가능성|상관관계|수 있|수도 있|"
                       r"\b(?:not|no|never|may|could|might|unclear|correlat\w*|hypothe\w*|caused by|induced by)\b", re.I)
_KOREAN_CAUSE = re.compile(r"^(.{1,36}?)(?:이|가|은|는)\s+(.{1,36}?)(?:을|를|에)\s*"
                           r"(?:직접\s*)?(?:유발|초래|야기|촉진|증가시|감소시|영향을\s*미)")


def prose_paragraphs(claims, sources):
    """Group adjacent verified prose without changing the evidence or structured rows."""
    titles = {s["id"]: s.get("title", "").strip() for s in sources}
    paragraphs = []
    previous = None
    count = 0
    for claim in claims:
        sid = claim["source_id"]
        text = claim["text"].strip()
        marker = f" [{sid}]"
        prose = (text.endswith((".", "?", "!")) and not text.startswith(("*", "-", "#", ">"))
                 and not re.search(r"\n|\||→| — |^\d+[.)]\s", text))
        if prose and previous == sid:
            title = titles.get(sid)
            if title and text.startswith(title + " 연구는 "):
                text = text.removeprefix(title + " 연구는 ")
            if count < 3 and len(paragraphs[-1]) + len(text) < 360 and not text.startswith(
                    ("다만", "그러나", "반면", "한편", "하지만")):
                paragraphs[-1] = paragraphs[-1].removesuffix(marker) + " " + text + marker
                count += 1
                continue
        paragraphs.append(text + marker)
        previous = sid if prose else None
        count = 1
    return paragraphs


def _date(value):
    m = _DATE.search(str(value))
    if not m:
        return ""
    try:
        date(*[int(x or 1) for x in m.groups()])
    except ValueError:
        return ""
    return "-".join(s.zfill(2) for s in m.groups() if s)


def _cause(left, right, quote):
    """Require ordered terms and an explicit predicate in a single source sentence."""
    for sentence in re.split(r"(?<=[.!?])\s+|\n", quote):
        a, b = sentence.find(left), sentence.find(right)
        if 0 <= a < b and not _NEGATIVE.search(sentence):
            middle = sentence[a + len(left):b]
            if _CAUSE.search(middle) or re.match(
                    r"^(?:을|를|에)\s*(?:직접\s*)?(유발|초래|야기|촉진|증가시|감소시|영향을\s*미)",
                    sentence[b + len(right):]):
                return True
    return False


def build(question, context, claims, citations):
    refs = {c["id"]: c for c in citations}
    pair = context["retrieval"] == "paper-comparison"
    survey = context["retrieval"] == "institution-survey"
    names = context.get("comparison_names", []) if pair else []
    columns = ["비교 기준", *names] if pair else ["자료", "핵심 내용"]
    if survey:
        columns = ["발표", "연구 주제", "주요 결과"]
    rows, events, figures, contrasts = [], [], [], []
    links = {"directed": [], "undirected": []}

    def link(kind, a, b, ids):
        a, b = a.strip(), b.strip()
        if not a or not b or a == b or max(len(a), len(b)) > 500:
            return
        edges = links[kind]
        for edge in edges:
            if (edge["a"], edge["b"]) == (a, b) or (kind == "undirected" and (edge["a"], edge["b"]) == (b, a)):
                edge["refs"] = list(dict.fromkeys(edge["refs"] + ids))
                return
        if len(edges) < 10:
            edges.append({"a": a, "b": b, "refs": ids})

    for claim in claims:
        sid = claim["source_id"]
        source = refs[sid]
        text = claim["text"].replace("**", "").strip()
        head, _, body = text.partition("\n")
        fields = claim.get("columns") or []
        if not (isinstance(fields, list) and all(isinstance(s, str) and s and s in text for s in fields)):
            fields = []
        if pair:
            if len(fields) == 3:
                rows.append({"cells": [fields[0], notes(fields[1]), notes(fields[2])], "refs": ["G2", "G3"]})
            continue
        when = _date(source.get("date"))
        topic = fields[0] if fields else head if body or len(head) <= 60 else source["label"]
        if not survey and not when and _date(head) and _date(head) == _date(claim["quote"]):
            when = _date(head)
        if when:
            events.append({"date": when, "label": topic, "refs": [sid]})
        if survey:
            cells = [when or "날짜 미상", topic, notes(fields[1] if len(fields) == 2 else body or head)]
        else:
            cells = [source["label"], notes(text)]
            axis = [x.strip() for x in head.split("|")]
            values = [x.strip() for x in body.split("|")]
            if len(axis) == 3 and len(values) == 2 and all(axis + values):
                contrasts.append((axis[1:], {"cells": [axis[0], *map(notes, values)], "refs": [sid]}))
        rows.append({"cells": cells, "refs": [sid]})
        for segment in re.split(r"[\n;]|(?<=[.!?])\s+", text):
            segment = segment.strip(" .")
            causal = _KOREAN_CAUSE.match(segment)
            if causal and not _NEGATIVE.search(segment) and _cause(*causal.groups(), claim["quote"]):
                link("directed", *causal.groups(), [sid])
            parts = re.split(r"\s*(→|->|—|↔)\s*", segment)
            for i in range(1, len(parts)-1, 2):
                a, op, b = parts[i-1:i+2]
                if op in {"→", "->"}:
                    if _cause(a, b, claim["quote"]):
                        link("directed", a, b, [sid])
                elif a in claim["quote"] and b in claim["quote"]:
                    link("undirected", a, b, [sid])

    if pair and len(names) == 2:
        for node in context.get("shared_nodes", [])[:5]:
            for name in names:
                link("undirected", name, node["label"], ["G1"])
        if context.get("direct_edges"):
            link("undirected", *names, ["G1"])
    if contrasts and all(c[0] == contrasts[0][0] for c in contrasts):
        columns, rows = ["비교 기준", *contrasts[0][0]], [r for _, r in contrasts]
    if len(events) >= 2 and (survey or re.search(r"시간|시계열|연도|연혁|역사|흐름|과정|chronolog|timeline", question, re.I)
                             or len(events) == len(rows)):
        events.sort(key=lambda event: event["date"].ljust(10, "~"))
        figures.append({"kind": "timeline", "title": "시간순으로 보는 연구", "events": events[:12]})
        if survey:
            rows.sort(key=lambda row: row["cells"][0].ljust(10, "~"))
    if not pair and not survey and not contrasts and not any(links.values()) and not figures:
        by_node = {ref.get("node_id"):ref for ref in citations if ref.get("node_id")}
        for a, b in context.get("cited_connections", []):
            if a in by_node and b in by_node:
                one, two = by_node[a], by_node[b]
                link("undirected", one["label"], two["label"], [one["id"],two["id"]])
        # A common answer is a grouping, not a claim of edges between the papers.
        items = [c for c in citations if c["kind"] != "graph"]
        if len(items) >= 2 and not links["undirected"]:
            for item in items[:8]:
                link("undirected", "함께 인용된 자료", item["label"], [item["id"]])
    for kind, edges in links.items():
        if edges:
            title = ("근거에 명시된 인과관계" if kind == "directed" else
                     "두 연구의 공통 연결" if pair else "관련 개념과 자료")
            figures.append({"kind": kind, "title": title, "edges": edges})
    evidence = claim_evidence.unique(link for c in claims for link in c.get("claim_evidence", []))
    return {"columns": columns, "rows": rows, "figures": figures,
            **({"claim_evidence": evidence} if evidence else {}),
            "title": "나란히 비교" if pair or contrasts else "연구별 주요 결과" if survey else "핵심 내용"}
