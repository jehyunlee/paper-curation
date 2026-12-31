"""Remove the retired five-point review rubric, without reformatting a paper."""
import re

_FRONT = re.compile(r"\A\ufeff?---[ \t]*\r?\n(?P<yaml>.*?)(?=^---[ \t]*\r?$)", re.M | re.S)
_RATINGS = re.compile(r"^(?:score|scores|verdict):[^\n]*(?:\n[ \t]+[^\n]*)*\n?", re.M)
# A couple of old reviews contain a duplicate "# Evaluation" just below the H2.
_EVALUATION = re.compile(
    r"^##[ \t]+Evaluation[ \t]*\r?$(?:\n[ \t]*\r?\n#[ \t]+Evaluation[ \t]*\r?$)?"
    r".*?(?=^#{1,2}[ \t]+|\Z)", re.I | re.M | re.S,
)
_RUBRIC = re.compile(
    r"^[ \t*|\-]*(?:총평\**[ \t]*[:：]|(?:Novelty|Overall|Technical Soundness|Significance|Clarity)"
    r"[ \t*|:：\-]*(?:[★⭐]|\d(?:\.\d+)?\s*/\s*5\b))", re.I | re.M)
_CODE = re.compile(r"^ {0,3}(?P<fence>[\x60]{3,}|~{3,})[^\n]*\n.*?(?:^ {0,3}(?P=fence)[ \t]*\r?$|\Z)",
                   re.M | re.S)
_VERDICT = re.compile(r"^[ \t*|\-]*총평\**[ \t]*[:：](?:[ \t]*\r?\n)*[^\r\n]*", re.M)


def without_evaluation(md: str) -> str:
    """Keep other headings, links and scientific results byte-for-byte."""
    front = _FRONT.match(md)
    start = front.end() if front else 0
    prefix = md[:start]
    if front:
        prefix = md[:front.start("yaml")] + _RATINGS.sub("", front["yaml"])
    body = md[start:]
    # Ignore literal headings and examples in code. Offsets into the original
    # remain valid, including non-ASCII text and CRLF endings.
    visible = _CODE.sub(lambda m: " " * len(m[0]), body)
    kept = [prefix]
    cursor = 0
    for section in _EVALUATION.finditer(visible):
        if not _RUBRIC.search(section[0]):
            continue
        end = section.end()
        if verdict := _VERDICT.search(section[0]):
            # Generated verdicts were one paragraph. Leave any independent
            # material the user may have added after the rubric.
            start = section.start() + verdict.end()
            end = start + len(body[start:end]) - len(body[start:end].lstrip("\r\n"))
        else:
            # A solitary scientific "Overall: 4/5" followed by an explanation
            # can be an actual result. Strip a scores-only list conservatively.
            values = [line for line in section[0].splitlines()[1:] if line.strip()]
            if not all(_RUBRIC.match(line) for line in values):
                continue
        kept.append(body[cursor:section.start()])
        cursor = end
    return "".join(kept) + body[cursor:]
