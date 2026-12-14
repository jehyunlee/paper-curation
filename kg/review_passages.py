"""Public review blocks shared by retrieval and reference validation."""
import re

SECTIONS = {
    "essence": "essence", "핵심": "essence", "요약": "essence",
    "motivation": "motivation", "동기": "motivation",
    "how": "how", "method": "how", "methods": "how", "방법": "how", "연구 방법": "how",
    "achievement": "achievement", "result": "achievement", "results": "achievement", "성과": "achievement", "결과": "achievement",
    "originality": "originality", "독창성": "originality",
    "limitation": "limitation", "limitations": "limitation", "limitation & further study": "limitation",
    "limitations & further study": "limitation", "limitation and further study": "limitation",
    "한계": "limitation", "한계점": "limitation", "한계 및 향후 연구": "limitation",
}
_PRIVATE = re.compile(
    r"개인(?:적(?:인)?)?\s*(?:메모|노트|의견|생각|평가)|사적\s*메모|(?:내|나의)\s*(?:생각|의견)|"
    r"메모(?!리)|관련\s*논문|참고\s*문헌|"
    r"^(?:#{1,6}|[-+]|\d+[.)])?\s*(?:개인(?:\s|$)|사견|비공개|내부용|비밀|기밀|노트(?:\s|$))|"
    r"\b(?:personal|private|confidential|internal only|notes?|related papers?|references|data artifacts?)\b", re.I)


def blocks(text, requested=None, *, legacy=False):
    """Yield section, first line number and the original contiguous text."""
    lines = text.lstrip("\ufeff").splitlines()
    front = bool(lines and lines[0].strip() == "---")
    section = "legacy" if legacy and not front else None
    fence, comment, block = None, False, []
    for number, raw in enumerate(lines, 1):
        line = raw.strip()
        if front:
            if number > 1 and line in ("---", "..."):
                front = False
        elif fence:
            if line.startswith(fence) and not line.strip(fence[0]):
                fence = None
        elif comment or "<!--" in line:
            comment = line.rfind("<!--") >= line.rfind("-->")
        elif line.startswith(("```", "~~~")):
            fence = line[:len(line) - len(line.lstrip(line[0]))]
        elif line.startswith("## "):
            section = SECTIONS.get(line[3:].strip().casefold())
        elif _PRIVATE.search(line.replace("*", "").replace("_", " ")):
            section = None
        elif line.startswith("# "):
            if section != "legacy":
                section = None
        elif (section and (requested is None or section == requested)
              and not line.startswith(("#", "!", ">", "<", "|", "[[", "*Fig", "---"))
              and not re.search(r"해당 내용 없음|zotero:|/Users/|mailto:|https?://|\]\(|"
                                r"[\w.+-]+@[\w.-]+\.\w+", line, re.I)):
            if not block:
                source = section
            block.append(raw)
            continue
        if block:
            yield source, number - len(block), "\n".join(block)
            block = []
    if block:
        yield source, len(lines) + 1 - len(block), "\n".join(block)
