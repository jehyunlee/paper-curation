"""Compare assigned topics across two cohorts without inferring priority in the literature."""
from collections import defaultdict
import re


AXIS = "새로 등장한 연구"
_NEW = re.compile(
    r"(?:과거|예전|이전|기존)(?:에|엔|의|자료|논문|서|는|은|만|중|대비|\s)*"
    r"(?:없(?:던|었|는)|(?:등장|나타나|보이|확인|관찰|다루|보고|발표|수록|찾아볼\s*수)"
    r"(?:하|되|돼|된|지|어|할\s*수|\s)*(?:않았?|못했?|없))|"
    r"(?:새롭게|새로이?|처음(?:으로)?)\s*(?:등장|나온|보인|보이|관찰|확인|나타난|나타나|제시|발표|다루|도입)|"
    r"(?:신규|새로운)\s*(?:세부\s*)?(?:연구|주제|분류|분야|사례)")
_WORDS = re.compile(r"이번엔|이번|과거|기존|예전|새롭게|새로이?|처음|신규|세부|하위|분류|카테고리|사례|예시|"
                    r"찾아|나타난|나타나|등장|보인|보이|않았|않|못했|었던|었|확인|위주|한정|쪽|중심|"
                    r"구체적인|예(?=를|가|시)|건지|것인지|건가|것일까|것들?|했는지|했나|했어|했을까|됐는지|됐나")


def requested(text):
    match = _NEW.search(text)
    return bool(match and not re.search(r"말고|제외|하지\s*마|아니라|빼고|(?:하|되)?지\s*(?:않|못)",
                                        text[match.end():]))


def without_intent(text):
    return _WORDS.sub("", _NEW.sub("", text))


def _categories(view, key, topic):
    """Include secondary assignments. Never compare conference labels to archive labels."""
    return {node["label"] for edge in view["adjacent"].get(key, ())
            if edge["relation"] == "subcategory"
            and (node := view["nodes"][edge["target"]]).get("topic") == topic and node.get("label")}


def _primary(view, paper, topic):
    classification = (view["nodes"][paper["id"]].get("classifications") or {}).get(topic)
    if isinstance(classification, dict):
        return classification.get("sub_category")
    if classification and len(classification) > 1:
        return classification[1]


def _representative(view, members, topic, name, review_sentence):
    # Pick a review about this assignment in preference to an incidental secondary tag.
    terms = set(re.findall(r"[a-z가-힣]{3,}", name.lower())) - {"for", "and", "model", "models"}

    def rank(p):
        title = set(re.findall(r"[a-z가-힣]{3,}", p["title"].lower()))
        return _primary(view, p, topic) != name, -len(terms & title), p["title"], p["id"]

    for paper in sorted(members, key=rank):
        if sentence := review_sentence(paper):
            return paper, sentence


def compare(view, context, current, prior, labels, sources, citations, question, topic, archive, *, review_sentence):
    """Only the screened cohorts contribute examples. The larger pool can only veto a claim."""
    by_id = {p["id"]: p for p in current + prior}
    assigned = {k: _categories(view, k, topic) for k in set(by_id).union(archive)} if topic else {}
    if any(assigned.values()):
        method = f"두 집단 모두 #{topic}의 주·보조 세부 분류로 대조했습니다."
    else:
        # Annual comparisons and older graphs can lack a shared topic taxonomy.
        # Use a single review classifier on both sides, never mix the schemes.
        assigned = {k: {p["sub"]} if p["sub"] and p["sub"] != "분야 미확인" else set()
                    for k, p in by_id.items()}
        method = "두 집단의 제목과 리뷰에 같은 세부 주제 분류 기준을 적용했습니다."
        archive = ()
    missing = sum(not names for names in assigned.values())
    new = defaultdict(list)
    for p in current:
        for name in assigned[p["id"]]:
            new[name].append(p)
    past = {name for p in prior for name in assigned[p["id"]]}
    outside = {name for k in archive for name in assigned[k]}
    unmatched = new.keys() - past
    seen = sorted(unmatched & outside)
    candidates = sorted(unmatched - outside)
    notes = [method]
    listed = any(p.get("listed_path") for p in current)
    if listed:
        notes.append("첨부 목록의 분류 경로는 학회 논문에만 표시했습니다.")
    rows, details = [], []
    if not new or not past:
        summary = "두 집단 중 한쪽에 비교할 수 있는 세부 분류가 없어 신규 사례를 판정하지 않았습니다."
        candidates = []
    else:
        summary = (f"{labels[0]} {len(current):,}편의 세부 분류 가운데 {labels[1]} {len(prior):,}편에서 "
                   f"확인되지 않은 분류는 {len(unmatched)}개입니다.")
        if archive:
            # The first sentence doubles as the cover summary in the HWPX export.
            summary = (f"{labels[0]}의 세부 분류 중 {context['cutoff_year']-1}년까지의 소장 자료에서 "
                       f"확인되지 않은 분류는 {len(candidates)}개입니다. "
                       f"학회 발표 {len(current):,}편과 과거 논문 {len(prior):,}편을 비교해 "
                       f"학회 쪽에만 있는 분류 {len(unmatched)}개를 찾았습니다.")
            notes.insert(0, f"#{topic}의 과거 자료 {len(archive):,}건을 대조해 기존 분류 {len(seen)}개를 제외했습니다.")
        if seen:
            notes.append("과거 소장 자료에서 따로 확인된 분류는 " + ", ".join(seen) + "입니다.")
    context.update(query=question, answer_plan="과거 자료에서 확인되지 않은 세부 연구 사례",
                   emerging=dict(method=method, archive_count=len(archive), missing=missing,
                                 unmatched=len(unmatched), excluded_seen=seen, candidates=candidates))
    if missing:
        notes.append(f"세부 분류가 없는 자료 {missing:,}건은 판정에서 제외했습니다.")
    notes.append("소장 자료의 분류 기록을 비교한 결과입니다. 다른 이름으로 분류된 선행 연구가 있을 수 있어 학계 최초인지는 알 수 없습니다.")
    for name in candidates:
        item = _representative(view, new[name], topic, name, review_sentence)
        if not item:
            notes.append(f"‘{name}’의 리뷰에서 인용할 수 있는 문장을 확인하지 못했습니다.")
            continue
        paper, sentence = item
        sid = f"G{len(sources)+1}"
        sources.append(dict(id=sid, title=paper["title"], text=sentence))
        citations.append(dict(id=sid, node_id=paper["id"], label=paper["title"], kind="paper",
                              cohort=labels[0], excerpt=sentence, url=paper["url"], date=paper["year"],
                              in_scope=paper["id"] in view["view_nodes"]))
        path = [paper.get("listed_path") or "미확인"] if listed else []
        rows.append(dict(cells=[*path, name, paper["title"]], refs=["G1", sid]))
        details.append(f"**{name}**\n{sentence} [{sid}]")
    basis = sources[0]["text"]
    mapping = [" · ".join(row["cells"]) for row in rows]
    sources[0]["text"] = citations[0]["excerpt"] = "\n".join([basis, summary, *mapping, *notes])
    context["direct_answer"] = "\n\n".join([f"**핵심 답변**\n{summary} [G1]", *details,
        "**판정 기준과 한계**\n" + " ".join(notes) + " [G1]", "**검색 범위**\n" + basis + " [G1]"])
    if rows:
        columns = (["첨부 분류"] if listed else []) + ["세부 분류", "대표 연구"]
        context["direct_presentation"] = dict(title=context["answer_plan"], columns=columns, rows=rows, figures=[])
    return sources, citations, context
