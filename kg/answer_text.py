"""Sentence boundaries and Korean report endings shared by tables and HWPX."""
from __future__ import annotations

import re

# A period within 25.2%, E. coli, U.S. or a dotted date isn't a sentence break.
_BREAK = re.compile(r"\n+|(?<=[!?。])\s+|(?<!\b[A-Za-z]\.)(?<!\bvs\.)(?<!\bet al\.)(?<=\.)[ \t]+(?=\S)")
_UNFINISHED = re.compile(r"(?:…[….。]*|\.{3,})$")
_L_STEMS = {"만든": "만듦", "만듭": "만듦", "이끈": "이끎", "이끕": "이끎",
            "줄어든": "줄어듦", "줄어듭": "줄어듦"}


def sentences(text):
    """Split prose, not evidence quotes or bibliography entries."""
    return [s.strip() for s in _BREAK.split(text.strip()) if s.strip()]


def nominal(text):
    """Keep the entire statement including negation, numbers and qualifications."""
    text = " ".join(text.replace("**", "").split())
    if _UNFINISHED.search(text):
        stem = _UNFINISHED.sub("", text).strip()
        if not stem.endswith(("다", "함", "임", "음", "됨", "필요", "확인", "검증", "분석")):
            # Never guess a result or a polarity that the model didn't finish.
            return "세부 내용 확인 필요"
        text = stem
    text = text.rstrip(".!?。 ")
    if not text.endswith("다") or len(text) < 2 or text.endswith(("캐나다", "과다", "마다")):
        return text
    if text.endswith("아니다"):
        return text[:-3] + "아님"
    if text.endswith("습니다"):
        stem = text[:-3]
    elif text.endswith("는다"):
        stem = text[:-2]
    else:
        # 한다 → 함, 합니다 → 함. In both forms the final consonant is replaced.
        polite = text.endswith("니다") and len(text) > 2
        stem = text[:-2] if polite else text[:-1]
        if stem and "가" <= stem[-1] <= "힣":
            code = ord(stem[-1])
            tail = (code - 0xAC00) % 28
            if tail == (17 if polite else 4):
                for suffix, replacement in _L_STEMS.items():
                    if stem.endswith(suffix):
                        return stem[:-len(suffix)] + replacement
                return stem[:-1] + chr(code - tail + 16)
        if polite:
            stem = text[:-1]
    if not stem:
        return text
    if not "가" <= stem[-1] <= "힣":
        return stem+"임"
    if stem.endswith(("어렵", "쉽", "가볍", "무겁", "롭")):
        return stem[:-1] + chr(ord(stem[-1])-17) + "움"
    if stem.endswith(("낫", "짓")):
        return stem[:-1] + ("나음" if stem[-1] == "낫" else "지음")
    code = ord(stem[-1])
    tail = (code - 0xAC00) % 28
    # A noun ending in a vowel can omit the copula (목표다 → 목표임).
    if not tail and not stem.endswith(("하", "되", "이", "크", "르", "쁘", "싸", "세")):
        return stem+"임"
    if tail in (0, 8):  # 크다 → 큼, 길다 → 긺
        return stem[:-1] + chr(code + (16 if not tail else 2))
    return stem + "음"


def notes(text):
    """Keep one complete thought per line, with no character-count cutoff."""
    return "\n".join(filter(None, (nominal(s) for s in sentences(text))))
