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
_PRIVATE_HEADING = re.compile(
    r"^(?:#{1,6}|[-+]|\d+[.)])?\s*(?:관련\s*논문|참고\s*문헌|"
    r"개인(?:\s|$)|사견|비공개|내부용|비밀|기밀|노트(?:\s|$))")
_PRIVATE_KOREAN = re.compile(
    r"개인(?:적(?:인)?)?\s*(?:메모|노트|의견|생각|평가)|사적\s*메모|(?:내|나의)\s*(?:생각|의견)|"
    # A reference heading ends a public section. A sentence about the number
    # of references or the number of AI-related papers is still review prose.
    r"메모(?!리)|(?:관련\s*논문|참고\s*문헌)\s*(?:[:：]|$)")
_PRIVATE_ENGLISH = re.compile(
    r"\b(?:personal|private|confidential|internal only|notes?|related papers?|references|data artifacts?)\b", re.I)
_LINK = re.compile(r"zotero:|/Users/|mailto:|https?://", re.I)
_EMAIL = re.compile(r"[\w.+-]+@[\w.-]+\.\w+")

# The same literal review excerpts appear in the local UI and the portable
# document. Never export only part of a line to remove a link or reference.
ADDRESS = re.compile(r"""(?ix)(?:(?:[a-z][\w+.-]*://|(?:file|zotero|obsidian|javascript|data|mailto):|www\.)
                 |(?:localhost|127\.\d+\.\d+\.\d+|\[::1\])\b
                 |(?:/|\\)(?:papers|Users|home|private|Volumes|tmp|docs|kg|\.cache|AppData)(?:/|\\)
                 |(?:\.\.?/|~/|[a-z]:\\)) [^\s<>"']*""")
_UNSAFE_EXCERPT = re.compile(
    r"[\x00-\x1f\x7f-\x9f\ud800-\udfff\ufffe\uffff]|\[\[|\]\s*\(|</?[a-z!][^>]*>"
    r"|\[\s*(?:[ABGS]\d+[^\]]*|\d+(?:\s*[,~–-]\s*\d+)*)\s*\]", re.I)


def safe_excerpt(text):
    return (isinstance(text, str) and bool(text.strip()) and not ADDRESS.search(text)
            and not _UNSAFE_EXCERPT.search(text) and not _excluded(text))


def _private(line):
    # An anchored heading need only be checked once. Keep separate word
    # searches so a heading alternative is not retried at every character.
    text = line.replace("*", "").replace("_", " ")
    return _PRIVATE_HEADING.match(text) or _PRIVATE_KOREAN.search(text) or _PRIVATE_ENGLISH.search(text)


def _excluded(line):
    # Searching for an email on every suffix of a long token is quadratic.
    return ("해당 내용 없음" in line or "](" in line
            or (":" in line or "/" in line) and _LINK.search(line)
            or "@" in line and _EMAIL.search(line))


def blocks(text, requested=None, *, legacy=False, section_names=SECTIONS, strict=False):
    """Yield section, first line number and the original contiguous text."""
    lines = text.lstrip("\ufeff").splitlines()
    front = bool(lines and lines[0].strip() == "---")
    section = "legacy" if legacy and not front else None
    fence, comment, block = None, False, []
    details = 0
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
        elif strict and (details or re.search(r"</?details\b", line, re.I)):
            details = max(0, details + len(re.findall(r"<details\b", line, re.I))
                          - len(re.findall(r"</details\b", line, re.I)))
            section = None
        elif line.startswith("## "):
            section = section_names.get(line[3:].strip().casefold())
        elif strict and (line.startswith("#") or re.search(r"</?[a-zA-Z][^>]*>", line)):
            section = None
        elif section and _private(line):
            section = None
        elif line.startswith("# "):
            if section != "legacy":
                section = None
        elif (section and (requested is None or section == requested)
              and not line.startswith(("#", "!", ">", "<", "|", "[[", "*Fig", "---"))
              and not _excluded(line)):
            if not block:
                source = section
            block.append(raw)
            continue
        if block:
            yield source, number - len(block), "\n".join(block)
            block = []
    if block:
        yield source, len(lines) + 1 - len(block), "\n".join(block)
