"""Match quantitative statements to sentences in the server's cited passages.

This is a conservative check of explicit measurements, not semantic entailment.
Qualitative statements link to relevant context for manual inspection.
"""
from __future__ import annotations

import json
import re

if __package__:
    from . import answer_text
else:
    import answer_text


class UnsupportedMeasurement(ValueError):
    """A measured result cannot be traced to its cited source."""


# Avoid treating an identifier such as GPT-4, F1, CIFAR-10 or ResNet50 as a measurement.
_AMOUNT = re.compile(
    r"(?<![A-Za-z0-9_.])(?<![A-Za-z]-)(?P<value>[+−-]?\d+(?:,\d{3})*(?:\.\d+)?)"
    r"\s*(?P<unit>%\s*(?:p(?:oint)?s?(?![a-z])|포인트)|퍼센트포인트|percentage points?|"
    r"%|퍼센트|percent\b|배|회|번|점|명|편|개|건|시간|분|초|일|년|단계|원|달러|"
    r"times\b|fold\b|×|x(?![a-z])|(?:ms|sec|s|mm|cm|km|kg|mg|hz|mb|gb|tb|kw|w|m|g)(?![a-z]))?",
    re.I,
)
_UNITS = {"퍼센트": "%", "percent": "%", "%포인트": "%p", "퍼센트포인트": "%p",
          "percentagepoints": "%p", "percentagepoint": "%p", "×": "배", "x": "배",
          "fold": "배", "번": "회", "s": "초", "sec": "초"}
_METRICS = {
    "정확도": r"정확도|정확률|accuracy|\bacc\b",
    "오류율": r"오류율|오차율|에러율|error rate",
    "오차": r"오차|오류|error",
    "정밀도": r"정밀도|precision",
    "재현율": r"재현율|recall|민감도|sensitivity",
    "F1": r"(?<![A-Za-z0-9])f[ -]?1(?!\d)",
    "AUROC": r"auroc|roc[ -]?auc",
    "AUC": r"\bauc\b",
    "RMSE": r"rmse|평균제곱근오차",
    "MAE": r"\bmae\b|평균절대오차",
    "MSE": r"\bmse\b|평균제곱오차",
    "성공률": r"성공률|success rate",
    "실패율": r"실패율|failure rate",
    "처리량": r"처리량|throughput",
    "속도": r"속도|speed",
    "지연시간": r"지연(?:\s*시간)?|latency",
    "비용": r"비용|cost",
    "메모리": r"메모리|memory",
    "소요시간": r"(?:학습|실행|연산|소요|추론)\s*시간|runtime",
    "손실": r"손실|loss",
    "효율": r"효율|efficiency",
    "성능": r"성능|performance",
    "특이도": r"특이도|specificity",
    "BLEU": r"bleu",
    "실행": r"실행\s*횟수|시행\s*횟수",
}
_METRIC = re.compile("|".join(f"(?P<m{i}>{pat})" for i, pat in enumerate(_METRICS.values())), re.I)
_DIRECTION = re.compile(
    r"(?P<up>증가|향상|높아|높였|높임|높이|높음|높았|상승|늘어|늘림|늘었|커졌|증대|개선|↑|"
    r"\b(?:increas\w*|improv\w*|higher|rose|grew|gain\w*)\b)"
    r"|(?P<down>감소|하락|줄어|줄임|줄이|줄였|축소|낮아|낮춤|낮추|낮췄|낮음|낮았|저하|절감|단축|악화|↓|"
    r"\b(?:decreas\w*|reduc\w*|lower|fell|declin\w*)\b)", re.I)
_NEGATED = re.compile(r"않|아님|아니|못(?:했|함|한|해|하)|없었|없음|\b(?:not|never|no|failed to)\b", re.I)
_MODEL = re.compile(r"(?<![\w.+-])(?:([A-Za-z][A-Za-z0-9_.+-]*)\s*모델|"
                    r"모델\s+([A-Za-z][A-Za-z0-9_.+-]*)(?![A-Za-z0-9_.+-]))"
                    r"(?!\s*(?:대비|(?:와|과)\s*비교|보다))")
_DEVICE_BEFORE = re.compile(r"(?<![A-Za-z0-9_-])(GPU|CPU)(?:를|는|가)?\s*$", re.I)
_DEVICE_AFTER = re.compile(r"^\s*(?:의\s*)?(GPU|CPU)(?![A-Za-z0-9_-])", re.I)
_BOUND_BEFORE = re.compile(r"(<=|>=|[<>≤≥])\s*$")
_BOUND_AFTER = re.compile(r"^\s*(?:을|를)?\s*(미만|이상|초과|이하|이내)")
_BOUNDS = {"<": "미만", ">": "초과", "<=": "이하", "≤": "이하", ">=": "이상", "≥": "이상"}
_COMPARISON = re.compile(
    r"(?<!\w)([\w.+-]{1,72}?)(?:\s+(?:모델|기법|방법|기준선))?(?:\s*대비|(?:와|과)\s*비교|보다)|"
    r"(?:vs\.?|compared (?:with|to)|relative to|against|than)\s+([\w.+-]+)", re.I)
_CONDITION = re.compile(
    r"(?<!\w)([\w+-]+?)(?<![은는이가을를])\s*(?:데이터셋|데이터\b|조건|환경|벤치마크|실험에서|평가에서|세트)|"
    r"(?<![\w%])([A-Za-z][A-Za-z0-9_.+-]*)에서|"
    r"(?:데이터셋|벤치마크|조건|환경|dataset|benchmark|condition|\bon)\s+([A-Za-z][A-Za-z0-9_.+-]*)|"
    r"(?<!\w)(학습|훈련|테스트|검증|시험|주간|야간|실내|실외|대조군|실험군)에서|"
    r"(?<!\w)(최대|최소|중앙값|평균(?!제곱|절대))|"
    r"(?<!\w)(훈련|학습|검증|시험|테스트|외부|내부|train|test|validation)\s*(?:자료|데이터|세트|셋|set|split)",
    re.I)
_WORD = re.compile(r"[a-z][a-z0-9+-]+|[가-힣]{2,}", re.I)
_PARTICLE = re.compile(r"(?:에서는|에서|으로|은|는|이|가|을|를|의|와|과|에|로|함|임)$")


def words(text):
    return {_PARTICLE.sub("", word.lower()) for word in _WORD.findall(text)}


def _context(pattern, sentence):
    return tuple(sorted({next(v for v in m.groups() if v).rstrip(".").casefold()
                         for m in pattern.finditer(sentence)}))


def _metric(match):
    return tuple(_METRICS)[int(match.lastgroup[1:])] if match else ""


def _parallel_models(text, amounts, metrics):
    """Pair explicit '각각' lists only when order and cardinality are unambiguous."""
    if len(amounts) < 2 or len(metrics) != 1:
        return ()
    prefix = text[:amounts[0].start()]
    if "각각" not in prefix or _MODEL.search(text[amounts[0].start():]):
        return ()
    labels = [(m[1] or m[2]).casefold() for m in _MODEL.finditer(prefix)]
    if len(set(labels)) == len(labels) == len(amounts) and len({a["unit"] for a in amounts}) == 1:
        return labels
    return ()


def measurements(sentence):
    """Bind a value to its nearby metric/predicate, keeping all explicit qualifiers."""
    text = sentence.replace("**", "")
    # The graph's own JSON counters encode their unit in the field name.
    text = re.sub(r'(논문 수"?\s*:\s*)(\d+)(?=\s*[,}]|$)', r'\1\2편', text)
    amounts = list(_AMOUNT.finditer(text))
    metrics = list(_METRIC.finditer(text))
    parallel = _parallel_models(text, amounts, metrics)
    comparison = condition = subjects = ()
    facts = []
    for i, amount in enumerate(amounts):
        value = amount["value"].replace(",", "").replace("−", "-")
        unit = re.sub(r"\s+", "", amount["unit"] or "").lower()
        # Ignore digits inside model names; preserve bare measured values.
        if not unit and re.match(r"[A-Za-z]", text[amount.end("value"):]):
            continue
        if any(m.start() <= amount.start() < m.end() for m in metrics):
            continue
        left = amounts[i-1].end() if i else 0
        right = amounts[i+1].start() if i+1 < len(amounts) else len(text)
        # Qualifiers may change within one sentence, e.g. "A에서 90%, B에서 80%".
        region = text[left:amount.start()] + (" " + text[amount.end():] if right == len(text) else "")
        comparison = _context(_COMPARISON, region) or comparison
        condition = _context(_CONDITION, region) or condition
        subjects = (parallel[i],) if parallel else _context(_MODEL, region) or subjects
        qualifiers = [*condition, *(name + " 모델" for name in subjects)]
        if unit == "개":
            device = (_DEVICE_BEFORE.search(text[left:amount.start()])
                      or _DEVICE_AFTER.match(text[amount.end():right]))
            if device:
                qualifiers.append(device[1].upper())
        # Bounds are local to the value, unlike a shared model or dataset.
        if match := _BOUND_BEFORE.search(text[left:amount.start()]):
            qualifiers.append(_BOUNDS[match[1]])
        if match := _BOUND_AFTER.match(text[amount.end():right]):
            qualifiers.append(match[1])
        before = [m for m in metrics if m.end() <= amount.start()]
        after = [m for m in metrics if amount.end() <= m.start() < right]
        metric = before[-1] if before else after[0] if after else None
        if after and before and before[-1].start() < left and "의" in text[amount.end():after[0].start()]:
            metric = after[0]
        tail = re.split(r"[,;]", text[amount.end():after[0].start() if after and before else right], 1)[0]
        prefix = text[max(left, metric.end() if metric and metric.end() <= amount.start() else 0):amount.start()]
        verb = _DIRECTION.search(tail) or _DIRECTION.search(re.split(r"[,;]", prefix)[-1])
        direction = ("증가" if verb.lastgroup == "up" else "감소") if verb else ""
        # Absolute targets can also be negated ("95%에 도달하지 못했다").
        if _NEGATED.search(tail) or _NEGATED.search(re.split(r"[,;]", text[left:amount.start()])[-1]):
            direction = ("부정 " + direction).strip()
        facts.append(dict(value=value, unit=_UNITS.get(unit, unit), metric=_metric(metric),
                          direction=direction, comparison=list(comparison), condition=qualifiers))
        if len(subjects) > 1 and len(amounts) > 1:
            facts[-1]["ambiguous"] = True
    return facts


def _supports(facts, original):
    other = measurements(original)
    # An absolute result is distinct from a delta, even at the same percentage.
    return all(not fact.get("ambiguous") and fact in other for fact in facts)


def unique(links):
    return list({(link["claim"], link["sentence_id"]): link for link in links}.values())


def _trend(sentence):
    """Only flag direct polarity conflicts with a single unambiguous metric."""
    metrics = {_metric(m) for m in _METRIC.finditer(sentence)}
    directions = {m.lastgroup for m in _DIRECTION.finditer(sentence)}
    if len(metrics) == len(directions) == 1:
        return metrics.pop(), directions.pop(), bool(_NEGATED.search(sentence))
    return None


def _sentences(sid, passage, originals):
    full = (originals or {}).get(sid, passage)
    if full == passage:
        for number, sentence in enumerate(answer_text.sentences(full), 1):
            yield number, sentence, sentence
        return
    # A user-selected quote may be only part of a sentence. Keep the quote
    # boundary when disclosing context. Never expand it to an entire JSON row.
    quoted = answer_text.sentences(passage)
    for number, sentence in enumerate(answer_text.sentences(full), 1):
        for fragment in quoted:
            escaped = json.dumps(fragment, ensure_ascii=False)[1:-1]
            plain = " ".join(sentence.replace("**", "").split())
            if any(" ".join(x.replace("**", "").split()) in plain for x in (fragment, escaped)):
                # A JSON line can hold unrelated records. Only the exact quoted
                # record is evidence, not the surrounding keys or values.
                yield number, fragment if sentence.lstrip().startswith("{") else sentence, fragment
                break


def evidence(text, sources, *, originals=None):
    """Return sentence links or None on unsupported measurements.

    Source IDs and sentence positions come from supplied text, never from the
    model. When validating quoted passages, originals holds the full sources.
    """
    links = []
    for claim in answer_text.sentences(text):
        facts = measurements(claim)
        trend = None if facts else _trend(claim)
        terms = words(claim)
        best = None
        conflict = matched = False
        for sid, passage in sources.items():
            for number, sentence, fragment in _sentences(sid, passage, originals):
                if facts and (not _supports(facts, sentence)
                              or (fragment != sentence and not _supports(facts, fragment))):
                    continue
                score = len(terms & words(fragment))
                if trend:
                    observed = _trend(fragment)
                    if observed and observed[0] == trend[0]:
                        if observed != trend:
                            conflict = True
                            continue
                        matched = True
                        score += len(terms) + 1
                if best is None or score > best[0]:
                    best = score, sid, number, fragment
        if conflict and not matched:
            return None
        if not best:
            if facts:
                return None
            continue
        score, sid, number, sentence = best
        if facts or score or (len(sources) == 1 and
                             len(answer_text.sentences(next(iter(sources.values())))) == 1):
            links.append(dict(claim=claim, source_id=sid, sentence_id=f"{sid}:S{number}",
                              quote=sentence, measurements=facts))
    return links
