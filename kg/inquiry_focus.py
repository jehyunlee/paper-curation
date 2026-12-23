"""Preserve a method constraint or two explicitly named fields in a research question."""
from __future__ import annotations

import re

if __package__:
    from . import answer_text, concepts, landscape, period
else:
    import answer_text, concepts, landscape, period


_PAIR = re.compile(
    r"([\w ·+-]{2,65}?)(?:에서(?:의)?|의)\s*"
    r"(?:(?:(?:사용|활용|적용|개발|제안)(?:한|된|하는|되는|하던)?|쓰는|쓴)\s*)?"
    r"(?:연구\s*)?(?:방법론?|기법|접근법|전략|기술|모델)(?:을|를|이|가)?\s+"
    r"([\w ·+-]{2,65}?)(?:에도?|에서(?:도)?|으?로도?)\s*(?:적용|응용|활용|전용|접목|이전|전이|도입)"
)


def transfer_pair(question):
    match = _PAIR.match(period.subject(question).strip())
    if not match:
        return None
    left, right = (re.sub(r"\s*분야$", "", " ".join(s.split())) for s in match.groups())
    if not left or not right or left == right or {left, right} & {"다른", "타", "인접", "이종"}:
        return None
    return [left, right]


_SAMPLES = r"(?:(?:실험|측정|라벨|학습|훈련|관측)\s*)?(?:데이터|자료|샘플|표본|시료)"
SCARCE = re.compile(
    r"(?:소량|소수|소규모|적은|제한된|희소한|부족한)(?:의)?\s*" + _SAMPLES
    + "|" + _SAMPLES + r"(?:가|이|는|은)?\s*(?:부족|희소|제한적|적은|적을|적어|적으면)"
    r"|저데이터|(?<![a-z])(?:few[- ]shot|low[- ]data|sparse[- ]data|data scarcity|"
    r"(?:small|limited|scarce) (?:experimental )?(?:data(?:sets?)?|samples))(?![a-z])",
    re.I,
)
EXPERIMENT = re.compile(r"(?:실험|실측|측정)\s*(?:자료|데이터|시료|표본|값)|experimental (?:data|samples)", re.I)
# A rejected option is not evidence for a constraint or a transferable method.
# Keep the check sentence-local so the next sentence can describe what was used.
_NEGATED = re.compile(
    r"아니|아닌|아님|아닙|않|말고|대신|배제|제외|미사용|없이|보다는|"
    r"(?:사용|적용|활용)한\s*적이?\s*없|안\s*(?:사용|쓰[는고지]|썼)|"
    r"\b(?:no|not|never|without|unlike|instead|rather than|in place of|"
    r"exclud(?:e[ds]?|ing)|omit(?:s|ted|ting)?|reject(?:s|ed|ing)?|avoid(?:s|ed|ing)?)\b|n['’]t\b",
    re.I,
)


def task(question):
    """Separate a low-data constraint from the phenomenon and task to be searched."""
    text = SCARCE.sub(" ", question)
    text = re.sub(r"하려면|하고자|할\s*때|하기에|하기\s*위한|하는\s*데", " ", text)
    return re.split(r"(?:어떤|무슨|좋은|추천할|권장할)\s*(?:연구\s*)?(?:방[법안]|전략|접근|기법|모델)", text)[0]


# Match each required term, including qualifiers such as 소재. A battery life
# estimate, for example, is not evidence about battery materials by itself.
_ALIASES = {
    "물성": r"물성|(?:재료|소재|분자|물질)\s*(?:의\s*)?(?:특성|성질)|(?:material[s]?|molecular|chemical|physical|mechanical|crystal)\s+propert(?:ies|y)|property prediction",
    "예측": r"예측|predict\w*|forecast\w*",
    "설계": r"설계|design\w*",
    "신약": r"신약|약물\s*(?:발굴|개발|탐색|설계|발견)|drug (?:discovery|design|development|screening)",
    "배터리": r"배터리|이차\s*전지|리튬\s*(?:이온\s*)?전지|batter(?:y|ies)|양극재|음극재",
    "소재": r"소재|재료|전극|양극|음극|분리막|전해질|materials?|electrodes?|cathodes?|anodes?|electrolytes?",
    "단백질": r"단백질|proteins?",
    "구조": r"구조|structures?|structural",
    "날씨": r"날씨|기상|weather",
    "분자": r"분자|molecul\w*",
}


def patterns(terms):
    required = []
    for term in sorted(terms - {"개발", "방법이", "있을까", "어떻게", "좋을까", "가장"}):
        term = re.sub(r"(?<=\w\w)개발$", "", term)
        # Korean task/domain compounds can also be written without spaces.
        for first in _ALIASES:
            if term.startswith(first) and (second := term[len(first):]) in _ALIASES:
                required.extend(patterns({first, second}))
                break
        else:
            required.append(landscape._alias(_ALIASES.get(term, re.escape(term))))
    return required


def score(patterns, title, summary):
    if not patterns:
        return 0
    weights = [6 if pat.search(title) else 3 if pat.search(summary) else 0 for pat in patterns]
    return sum(weights) if all(weights) else 0


_METHODS = concepts._METHOD + concepts._patterns({
    "gaussian-process": ("가우시안 프로세스", r"Gaussian process(?:es)?|가우시안\s*(?:과정|프로세스)"),
    "high-throughput": ("고속 스크리닝", r"high[- ]throughput screening|고속\s*스크리닝|대량\s*스크리닝"),
    "pretraining": ("사전학습", r"pre[- ]?train(?:ing|ed)|사전\s*학습"),
    "transfer": ("전이학습", r"transfer learning|전이\s*학습"),
    "simulation": ("분자 동역학", r"molecular dynamics|분자\s*동역학"),
    "generative": ("생성 모델", r"generative models?|생성\s*모델"),
    "llm": ("대규모 언어 모델", r"large language models?|LLMs?|대규모\s*언어\s*모델"),
})


def methods(text):
    """Term matches are leads for comparison, never proof of a successful transfer."""
    return {label for _, label, pattern in _METHODS if pattern.search(text)}


def passage(text, limit, relevant):
    """Prefer an intact sentence that carries a constraint or method over a clipped prefix."""
    if len(text) <= limit:
        return text
    for sentence in answer_text.sentences(text):
        if len(sentence) <= limit and relevant(sentence):
            return sentence
    return landscape._short(text, limit)


def limited_data(text, *, experiment=False):
    # A negative description of a baseline need not negate a later finding.
    return any(SCARCE.search(clause) and not _NEGATED.search(clause)
               and (not experiment or EXPERIMENT.search(clause))
               for s in answer_text.sentences(text) for clause in re.split(r"[,;]\s+", s))


def focused(data, scarce):
    relevant = limited_data if scarce else method_mentions
    summary, result, method, limit = data
    return (passage(summary, 360, relevant), passage(result, 660, relevant),
            passage(method, 450, relevant), landscape._short(limit, 500))


def method_mentions(text):
    return {label for line in answer_text.sentences(text)
            if not _NEGATED.search(line) and not concepts._UNCERTAIN.search(line) for label in methods(line)}


def shared_sources(index, groups):
    """One supporting reference per field and method, using only the delivered review excerpts."""
    left, right = groups.values()
    mentions = {}
    for sid in left + right:
        lines = index[sid].splitlines()[1:]  # Skip the header containing the user's field and the title.
        mentions[sid] = method_mentions("\n".join(line for line in lines if line.startswith(("문제 · ", "방법 · "))))
    shared = set().union(*(mentions[sid] for sid in left)) & set().union(*(mentions[sid] for sid in right))
    return {name: [next(sid for sid in side if name in mentions[sid]) for side in (left, right)]
            for name in sorted(shared)}
