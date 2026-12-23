"""Reading guidance based on the final citations, never a confidence estimate."""
import re
from collections import defaultdict

if __package__:
    from . import answer_text, claim_evidence
else:
    import answer_text, claim_evidence


# Projections, targets and negated comparisons are not observed changes.
_UNCLEAR = re.compile(
    r"않|아니|아님|못|없|불확실|미확인|가정|예상|목표|가능|예측|수 있|기대|가설|필요|"
    r"부족|단정|어렵|모른|지도 모르|틀렸|불충분|미흡|추정|추측|uncertain|insufficient|possibly|unclear|"
    r"할 것|할 경우|한다면|전망|[?…]|\.{3}|\b(?:no|not|never|may|might|could|would|"
    r"if|will|target|expect\w*|predict\w*)\b", re.I)
_QUALITY_CHANGE = re.compile(r"개선|악화|향상|저하|\b(?:improv\w*|gain\w*)\b", re.I)
_HIGHER_BETTER = {"정확도", "정밀도", "재현율", "특이도", "성공률", "F1", "AUROC", "AUC", "BLEU", "처리량"}
_GENERIC = {"기존", "이전", "기준", "기준선", "방법", "다른", "baseline", "control", "the"}
_SUBJECT = re.compile(r"(?<!\w)([A-Za-z][A-Za-z0-9_.+-]*)[은는이가의](?!\w)")


def _observation(sentence):
    """Require one explicit measured direction tied to a named comparison or model."""
    if len(sentence) > 450 or _UNCLEAR.search(sentence) or not re.search(r"\d", sentence):
        return None
    facts = claim_evidence.measurements(sentence)
    if len(facts) != 1:
        return None
    fact = facts[0]
    metric, direction = fact["metric"], fact["direction"]
    # Reuse the validator's sentence-level test to exclude mixed polarities
    # even if one local verb happens to be closest to the number.
    trend = claim_evidence._trend(sentence)
    if (not trend or trend[2] or direction not in {"증가", "감소"}
            or not metric or metric in {"성능", "효율", "실행"} or not fact["unit"]
            or (_QUALITY_CHANGE.search(sentence) and metric not in _HIGHER_BETTER)
            or not re.search("[1-9]", fact["value"]) or fact["value"].startswith("-")
            or fact.get("ambiguous") or "도달값" in fact["condition"]):
        return None
    comparison = tuple(fact["comparison"])
    models = {c.removesuffix(" 모델") for c in fact["condition"] if c.endswith(" 모델")}
    models.update(s.casefold() for s in _SUBJECT.findall(sentence) if not claim_evidence.metric_names(s))
    conditions = tuple(c for c in fact["condition"] if not c.endswith(" 모델"))
    if (len(comparison) > 1 or len(models) > 1 or _GENERIC.intersection(comparison)
            or not (comparison or models)):
        return None
    return (metric, fact["unit"], comparison, tuple(models)), direction, conditions


def _contrasts(papers):
    # Read source sentences, not the answer, model-provided values, or KG aggregates.
    groups = defaultdict(lambda: defaultdict(dict))
    for paper in papers:
        for sentence in answer_text.sentences(paper["excerpt"]):
            observation = _observation(sentence)
            if observation:
                key, direction, conditions = observation
                groups[key][direction][paper["node_id"], conditions] = paper["id"]

    candidates = {}
    for (metric, _, comparison, _), observations in groups.items():
        up, down = observations["증가"], observations["감소"]
        for (a, left), first in up.items():
            for (b, right), second in down.items():
                # Avoid cherry-picking when one paper reports both directions.
                if (a == b or (a, left) in down or (b, right) in up
                        or not comparison and (not left or left != right)):
                    continue
                if not left or not right:
                    caution = "평가 조건이 충분히 명시되지 않아 직접 비교하기 어렵습니다."
                elif left != right:
                    caution = "인용문에 나온 평가 조건이 달라 수치를 직접 비교하기 어렵습니다."
                else:
                    caution = "두 인용문에서 변화 방향이 다릅니다. 세부 실험 조건을 대조하세요."
                rank = (not comparison, not (left and left == right), not (left and right))
                if metric not in candidates or rank < candidates[metric][0]:
                    pair = dict(metric=metric, up=first, down=second, caution=caution)
                    candidates[metric] = rank, pair
    return [pair for _, pair in sorted(candidates.values(), key=lambda item: item[0])[:3]]


def _guidance(context, view, papers, graphs):
    if context.get("retrieval") == "opportunities" and context.get("opportunity_count"):
        return "기관 소속과 리뷰의 한계는 인용 자료에서 확인하세요. ‘검증할 가설’은 후속 연구 제안입니다."
    if view.get("insights"):
        return "연구별 결과는 인용문에서 확인하세요. ‘시사점’은 여러 자료를 종합한 해석입니다."
    if "종합 판단" in view.get("columns", ()):
        return "실험 결과와 조건은 인용문에서 확인하세요. ‘종합 판단’은 자료를 비교한 해석입니다."
    if context.get("retrieval") == "paper-recall" and papers:
        return "후보 순서는 단서와의 관련성을 추정한 결과입니다. 인용문에서 기억한 내용을 확인하세요."
    if graphs and not papers:
        return "KG 집계와 관계는 검색 범위에 포함된 자료에 한정됩니다."
    if papers:
        return "인용문에서 수치와 조건을 확인하세요. 원인이나 다른 환경에 대한 해석은 별도 검토가 필요합니다."
    return ""


def describe(result):
    """Count final paper nodes, attached excerpts and linked quantitative claims separately."""
    context, view = result.get("context", {}), result.get("presentation", {})
    sources = {c["id"]: c for c in result.get("citations", ()) if re.fullmatch(r"G[1-9]\d*", c.get("id", ""))}
    papers = [c for c in sources.values() if c.get("kind") == "paper" and c.get("node_id")]
    excerpts = [p for p in papers if (p.get("excerpt") or "").strip()]
    graphs = sum(c.get("kind") == "graph" for c in sources.values())
    # The validator attaches these links to the final view. A qualitative link
    # or a number merely mentioned in an excerpt is not a measured claim.
    checked = set()
    for link in view.get("claim_evidence", ()):
        sid = link.get("source_id")
        if (sid in sources and link.get("measurements") and link.get("claim") and link.get("quote")
                and re.fullmatch(sid + r":S[1-9]\d*", link.get("sentence_id", ""))
                and link["quote"] in (sources[sid].get("excerpt") or "")):
            checked.add((sid, link["claim"]))
    excluded = result.get("settings", {}).get("unverified_claims")
    return dict(cited_papers=len({p["node_id"] for p in papers}),
                excerpt_papers=len({p["node_id"] for p in excerpts}), graph_sources=graphs,
                checked_measurements=len(checked),
                excluded_claims=excluded if type(excluded) is int and excluded >= 0 else None,
                guidance=_guidance(context, view, papers, graphs),
                contrasts=_contrasts(excerpts) if len(excerpts) > 1 else [])
