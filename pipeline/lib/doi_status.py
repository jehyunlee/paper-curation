"""Compare the indexed publication DOI with independent front-matter evidence."""
from __future__ import annotations

from pathlib import Path
import re

from .doi import clean_doi


STATUSES = ("missing", "unverified", "verified", "conflict")
_LIMIT = 2500
_PLACEHOLDER = re.compile(
    r"(?:[-./]x{3,}(?:[-./]x+)+|/n{4,}(?:\.n{4,})?|/(?:to[-_]?be[-_]?assigned|pending|placeholder|s?x{4,}(?:-y+-z+-\d+)?))$", re.I)
_BODY = re.compile(
    r"^(?:#+\s*)?(?:\*{1,2})?(?:\d+[.)]?\s*)?(?:abstract|introduction|background|"
    r"related work|references?|bibliography|works cited|literature cited|"
    r"supplementary (?:information|material)|data availability|초록|서론|참고문헌)\b",
    re.I,
)
_CITATION = re.compile(
    r"^(?:\[\d+\]|\(\d+\)\s+[A-Z]|(?:see also|cited (?:in|by)|adapted from|"
    r"reprinted from|reproduced from|related articles?|original article available)\b)",
    re.I,
)
# A DOI in prose is not an assertion of this paper's identity. Accept a
# standalone identifier or a short publisher label, never a substring hit.
_IDENTIFIER = re.compile(
    r"^(?:#+\s*)?(?:(?:research |review )?article\s+|open(?: access)?\s+)?"
    r"(?:\*{0,2}(?:doi|digital object identifier)\b\*{0,2}\s*[:：]?\s*\*{0,2})?"
    r"<?(?:(?:https?://)?(?:dx\.)?doi\.org/)?"
    r"(10\.\d{4,9}/[^\s<>\[\]{}*]+)>?"
    r"(?:\s+(?:open(?: access)?|\d+ of \d+|published online:.*))?$",
    re.I,
)


def _header_dois(text: str) -> set[str]:
    candidates = set()
    for line in text.splitlines()[:40]:
        line = line.strip()
        if _BODY.match(line) or _CITATION.match(line):
            break
        match = _IDENTIFIER.fullmatch(line)
        if match:
            identifier = clean_doi(match[1])
            if identifier and not _PLACEHOLDER.search(identifier):
                candidates.add(identifier.casefold())
    return candidates


def classify_doi(doi: str, folder: Path) -> str:
    """Verify only a unique match in the paper itself, never in its review."""
    expected = clean_doi(str(doi or "")).casefold()
    if not expected or _PLACEHOLDER.search(expected):
        return "missing"
    text = folder / "text.md"
    if folder.is_symlink() or text.is_symlink() or not text.is_file():
        return "unverified"
    try:
        with text.open(encoding="utf-8-sig") as stream:
            sample = stream.read(_LIMIT + 1)
    except (OSError, UnicodeError):
        return "unverified"
    # A truncated line could turn a longer, unrelated DOI into an exact match.
    if len(sample) > _LIMIT:
        sample = sample[:_LIMIT].rpartition("\n")[0]
    found = _header_dois(sample)
    if not found:
        return "unverified"
    return "verified" if found == {expected} else "conflict"
