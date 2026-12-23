"""Evidence-first answers to a remembered paper, a methods overview or a publication ranking."""
import re

if __package__:
    from . import answer_text, concepts, period, query_intent, retrieval, works
else:
    import answer_text, concepts, period, query_intent, retrieval, works


_RECALL = re.compile(r"(?:전에|예전|이전|지난|언젠가|아까).{0,12}(?:읽|본|봤|보았|찾았)|"
                     r"(?:논문|연구|제목|이름).{0,14}(?:뭐였|무엇이었|뭐더라|기억이|기억나)|"
                     r"(?:제목|이름).{0,10}기억.{0,6}(?:안|않)")
_EXPLORE = re.compile(r"(?:방법|방식|접근법|기법|전략|알고리즘)(?:들|의\s*종류)?(?:에는|은|는|으로는|이|에)?\s*"
                      r"(?:어떤|뭐|무엇|종류|유형|목록|정리|나열|소개)|"
                      r"(?:어떤|무슨|다양한|여러)\s*(?:방법|방식|접근법|기법|알고리즘|전략)(?:들이?|이|이랑)?\s*(?:있|쓰|사용|활용)")
_COMPLEX = re.compile(r"비교|최선|가장|추천|최적|우열|장단점|비판|평가해|실패|한계|수치|순위|왜|후속|반례|"
                      r"차이|얼마나|몇\s*(?:개|편|건|가지)|\d+\s*(?:개|편|건|가지)|하지\s*말|제외|빼고")
_FILLER = set(("기억 기억나 기억이 안나 이전 전에 예전 지난 언젠가 아까 읽었던 봤던 보았던 읽은 논문인데 논문이었는데 "
               "그때 뭐였지 뭐였더라 뭐더라 무엇이었지 다시 찾고 싶은 제목 이름 좀 생각 여러 여러개 개가 논문 연구 "
               "있지 있나요 있나 하는 만드는 시키는 쓰는 사용 활용 이용 방법에는 방법 방법들 접근법 방식 기법 전략 "
               "어떤 무슨 등이 것들 것들이 것이 뭐가 정리 종류 소개 설명 생성하 가르쳐 사용한 과학적 과학적인 ai 인공지능").split())

# Expand related wording for candidate retrieval. What is actually visible to the
# reader always comes from one public review sentence, not from these aliases.
_ALIASES = (
    ("가설", "hypothesis", "hypotheses"), ("생성", "만드", "만들", "발굴", "generation", "generate"),
    ("토론", "토의", "토의하", "논쟁", "debate", "discussion"),
    ("llm", "llms", "언어모델", "언어 모델", "language model", "gpt", "gemini"),
    ("에이전트", "agent", "agents"), ("실험", "experiment"), ("예측", "prediction", "forecast"),
    ("배터리", "전지", "battery", "batteries"), ("물성", "properties", "property"),
    ("날씨", "기상", "weather"), ("자율실험실", "자율 실험실", "self-driving lab", "autonomous lab"),
    ("단백질", "protein"), ("시뮬레이션", "simulation"), ("검색", "retrieval"),
)
_BY_WORD = {term: group for group in _ALIASES for term in group if term not in {"gpt", "gemini"}}
_METHODS = [(label, pattern) for _, label, pattern in concepts._METHOD] + [
    ("다중 에이전트", re.compile(r"multi[- ]agent|다중\s*에이전트|멀티\s*에이전트", re.I)),
    ("지식 그래프", re.compile(r"knowledge graph|지식\s*(?:그래프|네트워크)", re.I)),
    ("트리 탐색", re.compile(r"tree[- ](?:based|search)|트리\s*(?:탐색|검색|구조)", re.I)),
    ("토론과 비평", re.compile(r"debate|critique|토론|상호\s*비평", re.I)),
    ("진화적 탐색", re.compile(r"evolutionary|진화적?\s*(?:탐색|알고리즘|최적화)", re.I)),
    ("프롬프트 설계", re.compile(r"prompt(?:ing| engineering)|프롬프팅|프롬프트\s*(?:설계|기법)", re.I)),
    ("미세 조정", re.compile(r"fine[- ]?tun|미세\s*조정", re.I)),
]


def _clues(terms):
    groups = dict.fromkeys(_BY_WORD.get(term, (term,)) for term in terms if term not in _FILLER)
    return [re.compile("|".join((r"(?<![a-z0-9])" + re.escape(t) + r"(?![a-z0-9])")
                                if t.isascii() else re.escape(t) for t in group), re.I)
            for group in groups], [t for group in groups for t in group]


def _matches(patterns, text):
    return {i for i, pattern in enumerate(patterns) if pattern.search(text)}


def _candidates(corpus, view, question, patterns, words):
    # BM25 and KG connections complement the digest search. Restrict the second
    # pass to papers in the projected view, never the entire shared digest map.
    scores, _ = corpus._scores(view, words)
    ranks, _, _ = retrieval.fuse(view, question, words, scores, root=corpus.root, semantic=False)
    eligible = []
    for key in ranks:
        node = view["nodes"][key]
        if node["kind"] != "paper":
            continue
        title = node["label"]
        hits = _matches(patterns, title + " " + (node.get("essence") or ""))
        eligible.append((len(hits), ranks[key], key))
    # Preserve both short-field and review-only matches.
    return list(dict.fromkeys([k for _, _, k in sorted(eligible, reverse=True)[:45]] +
                              [k for _, _, k in sorted(eligible, key=lambda x: (-x[1], x[2]))[:30]]))


def _examples(corpus, view, keys, patterns, explore):
    for rank, key in enumerate(keys):
        node = view["nodes"][key]
        raw, url = corpus._review(node, (), raw=True)
        if not raw or not url:
            continue
        title_hits = _matches(patterns, node["label"])
        for section, _, line in query_intent._sentences(raw):
            if section not in ("essence", "how", "originality", "achievement"):
                continue
            for quote in answer_text.sentences(line):
                if not (15 <= len(quote) <= 460) or re.search(r"\[[GS]\d+\]|(?:…|\.{3})$", quote):
                    continue
                hits = _matches(patterns, quote)
                coverage = len(hits | title_hits)
                if not hits or coverage < max(1, (len(patterns)*2+2)//3):
                    continue
                if explore:
                    if (section == "achievement" or concepts._UNCERTAIN.search(quote)
                            or re.search(r"사용하지 않|비교 대상|기준선|대조군|baseline", quote, re.I)):
                        continue
                    methods = [label for label, pattern in _METHODS if pattern.search(quote)]
                    if not methods or coverage != len(patterns):
                        continue
                else:
                    methods = [""]
                score = (coverage, len(hits), section == "essence", len(title_hits), -rank)
                yield score, key, url, quote, methods


def find(corpus, view, question, context, tokenize):
    if _COMPLEX.search(question) or re.search(r"(?:^|\s)(?:이|그|위|해당|앞서|앞의)\s*(?:논문|연구|사례|모델|내용|자료|방법)", question):
        return None
    recall = bool(_RECALL.search(question) and re.search(r"논문|제목|이름|뭐였|뭐더라", question))
    if not recall and not _EXPLORE.search(question):
        return None
    patterns, words = _clues(tokenize(question))
    if not patterns:
        return None
    keys = _candidates(corpus, view, question, patterns, words)
    examples = sorted(_examples(corpus, view, keys, patterns, not recall), key=lambda x: x[0], reverse=True)
    seen, labels, sources, citations, rows = set(), set(), [], [], []
    for score, key, url, quote, methods in examples:
        node = view["nodes"][key]
        work = works.key(node)
        label = next((m for m in methods if m not in labels), None) if not recall else ""
        if work in seen or label is None:
            continue
        seen.add(work)
        labels.add(label)
        sid = f"G{len(sources)+1}"
        title = re.sub(r"\[([GS]\d+)\]", r"(\1)", " ".join(node["label"].split()))
        sources.append(dict(id=sid, title=title, text=quote))
        citations.append(dict(id=sid, kind="paper", node_id=key, label=title, excerpt=quote,
                              url=url, date=node.get("date", ""), in_scope=key in view["view_nodes"]))
        mark = f"{score[0]}/{len(patterns)}" if recall else label
        rows.append(dict(cells=[mark, title, quote], refs=[sid]))
        if len(rows) == (3 if recall else 5):
            break
    if not rows:
        return None
    name = "기억한 단서로 찾은 논문" if recall else "접근법별 연구 사례"
    if recall:
        lead = (f"단서에 가장 가까운 후보는 **{sources[0]['title']}**입니다. [G1]\n"
                f"{sources[0]['text']} [G1]\n"
                "실제 열람 여부는 확인할 수 없습니다.")
        note = "제목과 리뷰 한 문장에서 찾은 단서 수를 표시합니다. 유사 표현도 포함하며, 실제 열람 기록은 확인하지 않습니다."
    else:
        lead = ("리뷰에서 확인한 접근법은 " + ", ".join(f"{r['cells'][0]} [{r['refs'][0]}]" for r in rows)
                + f"입니다.\n{sources[0]['text']} [G1]\n각 접근법의 사례를 한 편씩 골랐으며 성능 순위는 판단하지 않았습니다.")
        note = "검토한 후보에서 질문의 단서와 함께 언급된 방법별로 한 편씩 골랐습니다. 방법 간 성능 순위는 판단하지 않았습니다."
    body = [f"**{row['cells'][0]}** · {s['title']} [{s['id']}]\n{s['text']}" for row,s in zip(rows,sources)]
    answer = "\n\n".join(["**핵심 답변**\n" + lead, *body, "**검색 범위**\n" + period.describe(context) + note])
    eligible = {key for _, key, *_ in examples}
    distinct = len({works.key(view["nodes"][key]) for key in eligible})
    screening = {"검증 가능한 단서 문장 미확인": len(keys) - len(eligible),
                 "중복 판본": len(eligible) - distinct,
                 "상위 3편 외 후보" if recall else "접근법별 한 편씩 최대 5편 선별 후 남은 후보": distinct - len(seen)}
    context.update(retrieval="paper-recall" if recall else "method-examples", answer_plan=name,
                   screening={name: count for name, count in screening.items() if count},
                   direct_answer=answer, matched_count=len(seen), reviewed_candidates=len(keys),
                   direct_presentation=dict(title=name, columns=["일치 단서" if recall else "접근법", "논문", "리뷰 발췌"],
                                            rows=rows, figures=[]))
    return sources, citations, context


def ranking(question, sources, citations, context):
    """Serve publication counts directly; leave impact and analytical questions to synthesis."""
    table = context.get("ranking")
    if not table or not re.search(r"논문\s*수|최다|활발|편수|출판량|가장\s*많", question):
        return
    if re.search(r"영향력|인용|혁신|우수|질적|이유|왜|비교|설명|분석|사례|전략|상세|대표|제외|상위\s*\d+|하지\s*않", question):
        return
    if not sources:
        # Lack of review text blocks synthesis, but affiliation counts do not
        # depend on having a review for each paper.
        if not context.get("plan_error"):
            return
        title = "기관별 논문 수 산출 근거"
        sources.append(dict(id="G1", title=title, text=context.pop("plan_error")))
        citations.append(dict(id="G1", kind="graph", node_id=None, label=title, in_scope=False))
    tied = [name for rank, name, _ in table if rank == "1"]
    lead = ("공동 1위" if len(tied)>1 else "1위") + " · " + ", ".join(tied) + f" ({table[0][2]}편)"
    for source, citation in zip(sources, citations):
        citation["excerpt"] = source["text"]
    context.update(direct_answer=f"**핵심 답변**\n{lead} [G1]\n"
                   "공동 연구는 참여 기관별로 한 번씩 집계했습니다. 이 순위는 소장 논문 편수를 기준으로 합니다. [G1]"
                   f"\n\n**집계 기준**\n{sources[0]['text']} [G1]",
                   direct_presentation=dict(title="기관별 소장 논문 수", columns=["순위","기관","논문 수"],
                                            rows=[dict(cells=row, refs=["G1"]) for row in table], figures=[]))


def evidence(sources, citations, context):
    """Explicit graph-only request. Do not convert provider errors into another answer."""
    route = context["retrieval"]
    if route not in {"method", "paper-comparison", "transfer", "contrast"}:
        return
    reason = context.get("comparison_error") or context.get("plan_error")
    if reason:
        context.update(direct_answer=reason, answer_plan="검토할 근거가 부족합니다")
        return
    if len(sources) < 2:
        return
    groups = context.get("evidence_groups", {})
    labels = {"method": "조건에 맞는 방법과 한계", "paper-comparison": "두 논문의 연구 내용",
              "transfer": "분야별 연구 방법과 적용 조건", "contrast": "주제별 근거"}
    rows = []
    for source, citation in zip(sources, citations):
        # Reuse only the extracts prepared for this particular question.
        text = source["text"]
        citation["excerpt"] = text
        if source["id"] == "G1":
            continue
        side = " · ".join(name for name, group in groups.items() if source["id"] in group)
        if route == "paper-comparison":
            side = "첫째 논문" if source["id"] == "G2" else "둘째 논문"
            parts = text.split("\n\n")
        else:
            header, _, body = text.partition("\n")
            if route == "method" and " · " in header:
                qualifier = header.split(" · ")[1]
                if qualifier in ("간접 근거", "소량 실험 자료 언급"):
                    side = qualifier
            parts = body.splitlines()
        # Use complete sentences. The citation opens the longer review extract.
        excerpts = []
        for part in parts:
            for sentence in answer_text.sentences(part):
                if (len(sentence) <= 450 and not re.search(r"\[[GS]\d+\]|(?:…|\.{3})$", sentence)
                        and not (sentence.startswith("*") and not sentence.startswith("**") and sentence.endswith("*"))):
                    excerpts.append(sentence)
                    break
        if not excerpts:
            continue
        rows.append(dict(cells=[side, source["title"], "\n".join(excerpts[:3])], refs=[source["id"]]))
    if not rows or (route == "paper-comparison" and len(rows) != 2):
        return
    title = labels[route]
    lead = sources[0]["text"] + " [G1]"
    if route == "paper-comparison":
        # The full graph excerpt includes shared nodes and bibliography coverage.
        # Let each paper's own review establish the contrast first.
        names = context.get("comparison_names") or [row["cells"][0] for row in rows]
        if len(names) == len(rows):
            findings = [f"**{name}** · {row['cells'][2].splitlines()[0]} [{row['refs'][0]}]"
                        for name, row in zip(names, rows)]
            lead = ("\n".join(findings) + "\n두 논문의 공통 분류와 인용 관계는 연결 근거에서 확인할 수 있습니다. [G1]"
                    + "\n\n**연결 근거**\n" + lead)
    context.update(answer_plan=title, evidence_only=True,
                   direct_answer=f"**핵심 답변**\n{lead}",
                   direct_presentation=dict(title=title, columns=["구분", "논문", "리뷰에서 확인한 내용"],
                                            rows=rows, figures=[]))
