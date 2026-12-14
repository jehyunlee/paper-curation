"""Small deterministic routes for explicit bibliographic questions and exact counts."""
from __future__ import annotations

import re
import unicodedata

if __package__:
    from . import period, research, works
else:
    import period, research, works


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


def count(corpus, view, question, topics, mode):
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
        if not matches_topics(tags, required, mode):
            continue
        papers[k] = n
    if period.YEAR.search(question) or period.RECENT.search(question):
        records = research._metadata(corpus.root, {n.get("slug") for n in papers.values()})
        dates = {k: records.get(n.get("slug"), ("",))[0] or research._date(n.get("date"))
                 for k, n in papers.items()}
        window = period.resolve(question, dates.values(), context)
        papers = {k: n for k, n in papers.items() if dates[k][:4] in window}
    name = ({"intersection": " ∩ ", "exclusive": " 중 하나만 "}.get(mode, " ∪ ")).join("#"+t for t in topics) or "전체 소장 자료"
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


def section(question):
    """Pick a passage type from the request, ignoring quoted titles."""
    text = _QUOTED.sub(" ", question)
    if re.search(r"한계|약점|후속 과제|남긴 과제|일반화하기 어려|어려운 이유|개선 과제|후속 연구|더 검증|개선할|추가 검증|부족|제약|향후|남은 문제|취약|미해결|limitation|shortcoming|caveat"
                 r"|(?:판단|파악|추론|확인|평가)하기\s*어려|(?:주의|유의)할\s*점|검증\s*과제|주의사항|불확실", text, re.I):
        return "limitation"
    if re.search(r"성과|결과|달성|성능|보고한|얼마나 향상|findings?|results?", text, re.I):
        return "achievement"
    if re.search(r"방법|어떻게|구조|모형|모델|접근|기법|알고리즘|원리|설계|실험|기술|학습|어떤 식|수행|비교|method|approach"
                 r"|절차|프로토콜|단계별|(?:어떤|무슨|사용한)\s*(?:데이터|자료|표본|도구)|procedure|protocol", text, re.I):
        return "how"
    return ""


def passage(text, field, limit):
    """Verbatim evidence, retaining Markdown. Ignore notes, links and artifacts."""
    if not field:
        return ""
    chunks = []
    active = fenced = False
    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith(("```", "~~~")):
            fenced = not fenced
            continue
        if fenced:
            continue
        if line.startswith("#"):
            if line.startswith("## "):
                active = bool(re.match(field + r"\b", line[3:].strip(), re.I))
            elif not line.startswith("###") or re.search(r"artifacts?|notes?|related|메모|개인|참고|부록", line, re.I):
                active = False
            continue
        if active and re.search(r"^(?:메모|개인|notes?|관련 논문|related papers?)\s*[:：]", line, re.I):
            active = False
        if not active or len(line) < 12 or line.startswith(("!", "|", ">", "*Fig", "<", "[[", "---")):
            continue
        if re.search(r"해당 내용 없음|zotero:|/Users/|mailto:|https?://|<!--", line, re.I):
            continue
        if not chunks and len(line) > limit:
            stop = max((m.end() for m in re.finditer(r"[.!?](?=\s)", line[:limit])), default=0)
            if stop:
                chunks.append(line[:stop])
            continue
        if sum(map(len, chunks)) + len(chunks) + len(line) <= limit:
            chunks.append(line)
    return "\n".join(chunks)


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
