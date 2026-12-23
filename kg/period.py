"""Resolve a publication period before counting papers or selecting evidence."""
import re

YEAR = re.compile(r"(?<![\d./])(?:19|20)\d{2}(?![\d/]|\s*(?:자|단어|어절|토큰|words?|characters?|tokens?))", re.I)
RANGE = re.compile(r"(" + YEAR.pattern + r")\s*년?\s*(?:[-~～–—]|부터|에서|to|through)\s*(" + YEAR.pattern + r")(?:\s*년(?:까지|간|동안)?)?", re.I)
RECENT = re.compile(r"(?:최근|최신)\s*(?:(\d{1,2})\s*년(?:간)?)?|(?:last|past)\s+(\d{1,2})\s+years?|\b(?:recent|latest)\b", re.I)


def explicit(question):
    years = list(dict.fromkeys(YEAR.findall(question)))
    for match in RANGE.finditer(question):
        lo, hi = sorted(map(int, match.groups()))
        years = sorted(set(years) | {str(y) for y in range(lo, hi + 1)})
    return years


def subject(text):
    text = RECENT.sub(" ", RANGE.sub(" ", text))
    return re.sub(YEAR.pattern + r"\s*(?:년도?|연도)?(?:부터|까지|동안|이후|이전|에는|에|만|의|과|와|도|간|한정)?", " ", text)


def resolve(question, dates, context):
    """None means no time constraint. An empty tuple deliberately matches nothing."""
    years = explicit(question)
    recent = RECENT.search(question)
    if not years and not recent:
        return None
    if not years:
        dated = [int(d[:4]) for d in dates if d and YEAR.fullmatch(d[:4])]
        depth = max(1, int(recent[1] or recent[2] or 3))
        if dated:
            end = max(dated)
            years = [str(y) for y in range(end - depth + 1, end + 1)]
        context["period_basis"] = "조건에 맞는 자료의 최신 수록 연도 기준"
    elif len(years) == 1:
        year = int(years[0])
        if re.search(r"\d{4}\s*년?\s*(?:부터|이후)|\bsince\s*\d{4}", question, re.I):
            years = sorted({years[0]} | {d[:4] for d in dates if d and YEAR.fullmatch(d[:4]) and int(d[:4]) >= year})
        elif bound := re.search(r"\d{4}\s*년?\s*(까지|이전)", question):
            last = year - int(bound[1] == "이전")
            years = sorted({str(last)} | {d[:4] for d in dates if d and YEAR.fullmatch(d[:4]) and int(d[:4]) <= last})
    context["filter_years"] = years
    return tuple(years)


def describe(context):
    years = context.get("filter_years")
    if years is None:
        return ""
    if not years:
        return "수록 연도 미확인. "
    label = "·".join(years)
    if len(years) >= 3 and int(years[-1]) - int(years[0]) == len(years) - 1:
        label = f"{years[0]}~{years[-1]}"
    basis = context.get("period_basis", "")
    return f"{basis} {label}년으로 제한함. 연도 미상 제외. ".lstrip()
