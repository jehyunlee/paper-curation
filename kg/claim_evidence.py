"""Match quantitative statements to sentences in the server's cited passages.

This is a conservative check of explicit measurements, not semantic entailment.
Qualitative statements link to relevant context for manual inspection.
"""
from __future__ import annotations

import json
import re
import unicodedata

if __package__:
    from . import answer_text, landscape
else:
    import answer_text
    import landscape


class UnsupportedMeasurement(ValueError):
    """A measured result cannot be traced to its cited source."""


# A list label must precede actual content. Counts, bare numbers and dates remain.
_LIST_LABEL = re.compile(
    r"^[ \t]*(?:#{1,6}[ \t]+(?:\d+\.)+\d+[.)]|"
    r"(?:#{1,6}[ \t]+)?(?:\*\*|__)?(?:[1-9][0-9]?[.)]|\([1-9][0-9]?\)))"
    r"(?:\*\*|__)?[ \t]+(?=\S)")
_EMPHASIS = re.compile(r"\*\*|__|`")


def strip_list_labels(text):
    """Remove only leading list markers before a caller joins lines into prose."""
    return "\n".join(_LIST_LABEL.sub("", line) for line in text.split("\n"))


def _plain(text):
    """Match text_task.quoted's formatting tolerance within a single sentence."""
    return " ".join(_EMPHASIS.sub("", unicodedata.normalize("NFC", text)).split())


# Avoid treating an identifier such as GPT-4, F1, CIFAR-10 or ResNet50 as a measurement.
_UNIT = (
    r"%\s*(?:p(?:oints?)?(?![a-z])|포인트)|퍼센트\s*포인트|percentage points?(?![a-z])|"
    r"%|퍼센트|percent(?![a-z])|배|회|번|점|명|편|개|건|시간|분(?!야|류|석|자|포)|초|일|년|단계|원|달러|"
    r"×|(?:times|fold|x|ms|sec|s|mm|cm|km|kg|mg|hz|mb|gb|tb|kw|w|m|g)(?![a-z])")
_AMOUNT = re.compile(
    r"(?<![A-Za-z0-9_.])(?<![A-Za-z]-)(?P<value>[+−-]?\d+(?:,\d{3})*(?:\.\d+)?)"
    rf"\s*(?P<unit>{_UNIT})?",
    re.I,
)
_UNITS = {"퍼센트": "%", "percent": "%", "%포인트": "%p", "퍼센트포인트": "%p",
          "%point": "%p", "%points": "%p",
          "percentagepoints": "%p", "percentagepoint": "%p", "×": "배", "x": "배",
          "fold": "배", "번": "회", "s": "초", "sec": "초"}

# An automation scale is a pair of endpoints, not two unrelated numbers.
_LEVEL_RANGE = re.compile(
    r"(?<![\w.+−~-])(?:(?P<english>levels?)\s+)?(?P<lo>0|[1-9]\d?)\s*(?:단계\s*)?"
    r"(?:[~∼～–—-]|부터)\s*(?P<hi>[1-9]\d?)(?:\s*(?P<korean>단계))?"
    rf"(?![a-z0-9]|[.,]\d|\s*(?:{_UNIT}))", re.I)
_LEVEL_CARDINALS = "한 두 세 네 다섯 여섯 일곱 여덟 아홉 열".split()
_LEVEL_WORD = re.compile(r"(?<!\w)(" + "|".join(_LEVEL_CARDINALS) + r")\s*단계")
_SINGLE_LEVEL = re.compile(r"(?<!\w)level\s+$", re.I)
_LEVEL_CLASS = re.compile(r"\s*(?:로\s*(?:구분|분류|나누|나눴|나뉘)|(?:의\s*)?(?:분류|구분|자동화\s*기준))")
_LEVEL_RESULT = re.compile(
    r"달성|도달|도입|실현|성공|획득|구현|실증|완성|자동화(?=\s*(?:하|한|함|했|된|되|됐))|"
    r"achiev|reach|implement|demonstrat|complet|automated", re.I)
_LEVEL_DENIAL = re.compile(r"미달성|미도달|(?<!\w)(?:안|못)\s|거부|불가|실패|없")


def _level_roles(text, amounts):
    """Keep the two ends together and distinguish classification from attainment."""
    if "단계" not in text and "level" not in text.lower():
        return {}
    roles = {}
    positions = {a.start("value") for a in amounts}
    for match in _LEVEL_RANGE.finditer(text):
        lo, hi = match.start("lo"), match.start("hi")
        if ((match["english"] or match["korean"]) and lo in positions and hi in positions
                and int(match["lo"]) < int(match["hi"])):
            roles[lo] = roles[hi] = f"단계 범위 {match['lo']}~{match['hi']}"
    attainment = " ".join(m[0].casefold() for m in _LEVEL_RESULT.finditer(text))
    if _LEVEL_DENIAL.search(text):
        attainment = ("부정 " + attainment).strip()
    for amount in amounts:
        pos = amount.start("value")
        if pos not in roles and not amount["unit"] and _SINGLE_LEVEL.search(text[:pos]):
            roles[pos] = "단일 수준"
        if len(amounts) == 1 and amount["unit"] == "단계" and _LEVEL_CLASS.match(text[amount.end():]):
            roles[pos] = "분류 단계 수"
        if attainment and (pos in roles or amount["unit"] == "단계"):
            roles[pos] = f"{roles[pos]} · {attainment}" if pos in roles else attainment
    return roles

# A conference edition is the same dated event whether the year is joined to
# the venue name, follows it with a space, or precedes it with the Korean 년.
# Keep it as a checkable fact. Never assign years to counts such as "ICML 2026편".
_VENUE = "(?:" + "|".join(map(re.escape, landscape.VENUES)) + ")"
_YEAR = r"(?:19|20)\d\d"
_JOINED_VENUE = re.compile(rf"(?<![A-Za-z0-9_.])({_VENUE})[-_]?(?={_YEAR}(?!\d))", re.I)
_EDITION = re.compile(
    rf"(?<![A-Za-z0-9_.])(?:({_VENUE})\s+({_YEAR})"
    rf"(?:년|(?!\s*(?:{_UNIT})|[a-z0-9_]|[.,]\d))"
    rf"|({_YEAR})(?:년\s*|\s+)({_VENUE})(?![a-z0-9]))", re.I)
_VENUE_END = re.compile(rf"(?<![A-Za-z0-9_.])({_VENUE})\s+$", re.I)
# Restrict version detection to named model/dataset families. "accuracy 3"
# must remain a measurement. A changed identifier must still fail verification.
_IDENTIFIER = re.compile(
    r"(?<![a-z0-9_.])(?:(AlphaFold|Boltz|Llama|ResNet|CIFAR|GPT|BERT)[ -]?(\d+(?:\.\d+)*)"
    rf"(?!\s*(?:{_UNIT})|차원|[a-z0-9_]|[.,]\d)|([1-9])(?:D(?![a-z0-9])|차원))", re.I)


def _identifier(match):
    return (match[1] + match[2]).casefold() if match[1] else match[3] + "d"


def _identifiers(text):
    return {_identifier(m) for m in _IDENTIFIER.finditer(_plain(text))}


# ASCII word boundaries keep Korean particles out of English abbreviations (MAE는).
_METRICS = {
    "정확도": r"정확도|정확률|accuracy|(?a:\bacc\b)",
    "오류율": r"오류율|오차율|에러율|error rate",
    "오차": r"오차|오류|error",
    "정밀도": r"정밀도|precision",
    "재현율": r"재현율|recall|민감도|sensitivity",
    "F1": r"(?<![A-Za-z0-9])f[ -]?1(?!\d)",
    "AUROC": r"auroc|roc[ -]?auc",
    "AUC": r"(?a:\bauc\b)",
    "RMSE": r"rmse|평균제곱근오차",
    "MAE": r"(?a:\bmae\b)|평균절대오차",
    "MSE": r"(?a:\bmse\b)|평균제곱오차",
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
    # In 'MNIST 기반 벤치마크' the dataset is MNIST. In a heading about
    # building a benchmark, the connective '기반' alone is not a dataset.
    r"(?<!\w)([a-z][a-z0-9_.+-]*|야간|주간|실내|실외|학습|훈련|검증|테스트|시험|외부|내부|대조군|실험군)"
    r"\s+기반\s*(?:벤치마크|데이터셋)|"
    r"(?<!\w)(?!기반\s*벤치마크\s*(?:구축|설계|개발|구성))"
    r"([\w+-]+?)(?<![은는이가을를])\s*(?:데이터셋|데이터\b|조건|환경|벤치마크|실험에서|평가에서|세트)|"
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


def metric_names(text):
    """Canonical metrics for ranking Korean or English review evidence."""
    return {_metric(match) for match in _METRIC.finditer(text)}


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
    text = _plain(_LIST_LABEL.sub("", sentence))
    if "단계" in text:
        text = _LEVEL_WORD.sub(lambda m: f"{_LEVEL_CARDINALS.index(m[1]) + 1}단계", text)
    text = _JOINED_VENUE.sub(r"\1 ", text)
    text = _EDITION.sub(lambda m: f"{m[1] or m[4]} {m[2] or m[3]}년", text)
    text = _IDENTIFIER.sub(_identifier, text)
    # The graph's own JSON counters encode their unit in the field name.
    text = re.sub(r'(논문 수"?\s*:\s*)(\d+)(?=\s*[,}]|$)', r'\1\2편', text)
    # Filter identifier digits before calculating neighbouring value boundaries:
    # the "3" in "3D" belongs to the subject of the next result.
    amounts = [a for a in _AMOUNT.finditer(text)
               if a["unit"] or not re.match(r"[A-Za-z]", text[a.end("value"):])]
    levels = _level_roles(text, amounts)
    metrics = list(_METRIC.finditer(text))
    parallel = _parallel_models(text, amounts, metrics)
    comparison = condition = subjects = ()
    identifiers = set()
    edition = ""
    pending_edition = ambiguous_edition = False
    facts = []
    for i, amount in enumerate(amounts):
        value = amount["value"].replace(",", "").replace("−", "-")
        unit = re.sub(r"\s+", "", amount["unit"] or "").lower()
        if any(m.start() <= amount.start() < m.end() for m in metrics):
            continue
        left = amounts[i-1].end() if i else 0
        right = amounts[i+1].start() if i+1 < len(amounts) else len(text)
        # Qualifiers may change within one sentence, e.g. "A에서 90%, B에서 80%".
        region = text[left:amount.start()] + (" " + text[amount.end():] if right == len(text) else "")
        comparison = _context(_COMPARISON, region) or comparison
        # Only the training split aliases are interchangeable. Keep validation
        # and test splits, benchmark names and numerical qualifiers separate.
        condition_text = re.sub(r"(?<!\w)훈련(?=\s*(?:자료|데이터|세트|셋))", "학습", region)
        condition = _context(_CONDITION, condition_text) or condition
        subjects = (parallel[i],) if parallel else _context(_MODEL, region) or subjects
        qualifiers = [*condition, *(name + " 모델" for name in subjects)]
        if role := levels.get(amount.start("value")):
            unit = "단계"
            qualifiers.append(role)
        if unit == "년" and (venue := _VENUE_END.search(text[:amount.start()])):
            qualifiers.append(venue[1].casefold())
            edition = f"{venue[1].casefold()} {value}"
            ambiguous_edition = pending_edition
            pending_edition = True
            identifiers = set()
        else:
            # A sentence can report multiple editions or model versions. Tie
            # each result to its local subject rather than any name in the text.
            identifiers = _identifiers(region) or identifiers
            pending_edition = False
            qualifiers.extend(sorted(identifiers.difference(qualifiers)))
            if edition:
                qualifiers.append(edition)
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
        before_verb = _DIRECTION.search(re.split(r"[,;]", prefix)[-1])
        verb = _DIRECTION.search(tail) or before_verb
        direction = ("증가" if verb.lastgroup == "up" else "감소") if verb else ""
        # Compare "increased to" with "로 증가", keeping "increased by" distinct.
        if (unit in {"%", "퍼센트", "percent"} and verb
                and (re.match(r"\s*(?:으?로|까지)", tail)
                     or (verb is before_verb and verb.string[verb.end():].strip().lower() == "to"))):
            qualifiers.append("도달값")
        # Absolute targets can also be negated ("95%에 도달하지 못했다").
        if _NEGATED.search(tail) or _NEGATED.search(re.split(r"[,;]", text[left:amount.start()])[-1]):
            direction = ("부정 " + direction).strip()
        facts.append(dict(value=value, unit=_UNITS.get(unit, unit), metric=_metric(metric),
                          direction=direction, comparison=list(comparison), condition=qualifiers))
        if ((len(subjects) > 1 or len(identifiers) > 1) and len(amounts) > 1
                or (ambiguous_edition and not pending_edition)):
            facts[-1]["ambiguous"] = True
    return facts


def _comparable(fact):
    # Drop only trailing fractional zeros for comparison. Preserve the displayed precision.
    value = fact["value"]
    return dict(fact, value=value.rstrip("0").rstrip(".")) if "." in value else fact


def _supports(facts, original, claim=None):
    # A list of several subjects followed by several values admits no safe
    # reassignment. It can still be quoted verbatim, including the full context.
    if claim == original:
        return True
    other = [_comparable(fact) for fact in measurements(original)]
    # Only a single explicit 1..N classification licenses the count N. Do not
    # infer a numbering scheme in reverse, or turn an upper bound into a count.
    if len(facts) == 1 and "분류 단계 수" in facts[0]["condition"] and len(other) == 2:
        scale = f"단계 범위 1~{facts[0]['value']}"
        source = _plain(original)
        match = _LEVEL_RANGE.search(source)
        if (scale in other[0]["condition"] and dict(other[0], value=facts[0]["value"]) == other[1]
                and match and _LEVEL_CLASS.match(source[match.end():])
                and not _NEGATED.search(source) and not other[1]["direction"]):
            other.append(dict(other[1], condition=["분류 단계 수" if c == scale else c
                                                   for c in other[1]["condition"]]))
    # An absolute result is distinct from a delta, even at the same percentage.
    return all(not fact.get("ambiguous") and _comparable(fact) in other for fact in facts)


def unique(links):
    return list({(link["claim"], link["sentence_id"]): link for link in links}.values())


def _trend(sentence):
    """Only flag direct polarity conflicts with a single unambiguous metric."""
    sentence = _plain(sentence)
    metrics = {_metric(m) for m in _METRIC.finditer(sentence)}
    directions = {m.lastgroup for m in _DIRECTION.finditer(sentence)}
    if len(metrics) == len(directions) == 1:
        return metrics.pop(), directions.pop(), bool(_NEGATED.search(sentence))
    return None


def _numbered_sentences(text):
    """Skip split-off list markers like '1.' without renumbering source sentences."""
    number = 0
    for line in text.split("\n"):
        label = _LIST_LABEL.match(line)
        for i, sentence in enumerate(answer_text.sentences(line)):
            number += 1
            if i == 0 and label and sentence == label[0].strip():
                continue
            yield number, sentence


def _sentences(sid, passage, originals):
    full = (originals or {}).get(sid, passage)
    if full == passage:
        for number, sentence in _numbered_sentences(full):
            yield number, sentence, sentence
        return
    # A user-selected quote may be only part of a sentence. Keep the quote
    # boundary when disclosing context. Never expand it to an entire JSON row.
    quoted = [(part, _plain(part), _plain(json.dumps(part, ensure_ascii=False)[1:-1]))
              for _, part in _numbered_sentences(passage)]
    for number, sentence in _numbered_sentences(full):
        plain = _plain(sentence)
        for fragment, literal, escaped in quoted:
            if literal and (literal in plain or escaped in plain):
                # A JSON line can hold unrelated records. Only the exact quoted
                # record is evidence, not the surrounding keys or values.
                yield number, fragment if sentence.lstrip().startswith("{") else sentence, fragment
                break


def _mismatch(facts, sources, originals):
    """Diagnose a rejection using fixed codes only. Never combine facts for approval."""
    if any(fact.get("ambiguous") for fact in facts):
        return "ambiguous"
    observed = []
    located = False
    for sid, passage in sources.items():
        for _, sentence, fragment in _sentences(sid, passage, originals):
            located = True
            if fragment != sentence and _supports(facts, fragment) != _supports(facts, sentence):
                return "quote_boundary"
            observed.extend(_comparable(fact) for fact in measurements(fragment))
    if not observed:
        return "quote_boundary" if originals and not located else "unsupported"
    for fact in facts:
        target = _comparable(fact)
        possible = observed
        for field in ("value", "unit", "metric", "direction", "condition", "comparison"):
            possible = [other for other in possible if other[field] == target[field]]
            if not possible:
                return field
        if target not in possible:
            return "ambiguous"
    return "sentence_scope"


def evidence(text, sources, *, originals=None, issues=None):
    """Return sentence links or None on unsupported measurements.

    Source IDs and sentence positions come from supplied text, never from the
    model. When validating quoted passages, originals holds the full sources.
    An optional issues list receives one code for the first rejected sentence.
    """
    links = []
    for _, claim in _numbered_sentences(text):
        facts = measurements(claim)
        identifiers = _identifiers(claim)
        trend = None if facts else _trend(claim)
        terms = words(claim)
        best = None
        conflict = matched = False
        for sid, passage in sources.items():
            for number, sentence, fragment in _sentences(sid, passage, originals):
                if identifiers and (not identifiers.issubset(_identifiers(fragment))
                                    or (fragment != sentence and not identifiers.issubset(_identifiers(sentence)))):
                    continue
                if facts and (not _supports(facts, sentence, claim)
                              or (fragment != sentence and not _supports(facts, fragment, claim))):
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
            if issues is not None:
                issues.append("trend")
            return None
        if not best:
            if facts or identifiers:
                if issues is not None:
                    issues.append(_mismatch(facts, sources, originals) if facts else "unsupported")
                return None
            continue
        score, sid, number, sentence = best
        if facts or identifiers or score or (
                len(sources) == 1 and len(answer_text.sentences(next(iter(sources.values())))) == 1):
            links.append(dict(claim=claim, source_id=sid, sentence_id=f"{sid}:S{number}",
                              quote=sentence, measurements=facts))
    return links
