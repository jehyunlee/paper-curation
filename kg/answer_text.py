"""Sentence boundaries and Korean report endings shared by tables and HWPX."""
from __future__ import annotations

import re

# A period within 25.2%, E. coli, U.S. or a dotted date isn't a sentence break.
_BREAK = re.compile(r"\n+|(?<=[!?。])\s+|(?<=다\.)(?=[가-힣A-Za-z0-9])|(?<!\b[A-Za-z]\.)(?<!\bvs\.)(?<!\bet al\.)(?<=\.)[ \t]+(?=\S)")
_UNFINISHED = re.compile(r"(?:…[….。]*|\.{3,})$")
_L_STEMS = {"만든": "만듦", "만듭": "만듦", "이끈": "이끔", "이끕": "이끔",
            "줄어든": "줄어듦", "줄어듭": "줄어듦"}
# Nouns that end in 다 take the copula ('소속은 캐나다' → '캐나다임'). '과다' is the noun only as its own
# word ('공급 과다'); '성과다', '결과다' and '효과다' are a noun with the copula 다.
_NOUN_DA = re.compile(r"(?:캐나다|바다|플로리다|네바다|(?<![가-힣])과다)$")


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
    if not text.endswith("다") or len(text) < 2 or text.endswith("마다"):
        return text
    if _NOUN_DA.search(text):
        return text + "임"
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


# Report prose names the research, never how the report was produced. A model sometimes
# writes about the input of its call ("이 배치의 …") or calls a line of approaches a "갈래".
# Only '이·이번·현재' with a complete particle is a reference to that input: '로프 경로 배치',
# '이 배치도', '각 배치에서 기울기를 계산' or '전체 배치 크기' describe the research and stay.
_BATCH_REFERENCE = re.compile(
    r"(?<![가-힣A-Za-z0-9])(?:이|이번|현재)\s*(?:상세\s*)?배치"
    r"(?:\s*(?:논문|연구|자료)들?(?:의|은|는|이|가|을|를|에서는|에서|도)?"
    r"|\s*(?:안|내|전반)(?:에서는|에서도|에서|의|에는|적으로)?"
    r"|에서는|에서도|에서|에는|에도|의|는|은|가|를|도|에\s*속한|에\s*포함된)(?![가-힣])\s*")


def without_meta(text):
    """Drop references to the model's input batch; '갈래' becomes '범주', which keeps the particle."""
    return " ".join(re.sub(r"갈래(?!꽃)", "범주", _BATCH_REFERENCE.sub("", text)).split())


# Only transform recognized predicates. '포함', '책임', '프레임' are themselves nouns.
_REPORT_ACTIONS = (
    "필요 요구 확인 검증 실시 제시 실증 입증 분석 정리 관찰 실험 시험 수행 비교 종합 평가 판단 한정 "
    "발표 연구 보고 증명 주장 제안 규명 예측 달성 발견 확대 감소 증가 개선 향상 저하 상승 하락 유지 "
    "구축 구성 검토 도입 제공 학습 개발 설계 최적화 선정 선택 분류 자동화 처리 해결 적용 "
    "보완 작용 사용 활용 지원 결합 연결 분리 분해 연계 해석 반영 추정 점검 보강 판별 의존 검색 "
    "논의 부상 채택 정의 변환 세분화 통합 정제 주입 정렬 보정 갱신 측정 관측 보존 추출 "
    "수립 생성 강화 제어 제한 주도 시도 포함 확보 집중 확장 완화 강조 탐색 대조 "
    "발전 공개 지속 재현 대체 부재 시사 기록 유도 반복 전환 조사 도출 제거 도달 예시 "
    "임베드 겨냥 압축 설정 판정 포착 뒷받침 집계 시연 단축 조합 작성 진행 피력 규정 선별 테스트 "
    "발생 고려 제약 충족 담당 차지 입수 인식 권고 결정 관리 관여 주목 설득 설명 일치 구분 추천 "
    "중시 주력 추구 작동 동작 대응 실행 선호 전제 병행 보장 검출 촉진 "
    "언급 기여 조정 규제 통제 재검토 전개 제기 초과"
).split()
_ACTION_END = re.compile(
    r"("
    + "|".join(sorted(set(_REPORT_ACTIONS), key=len, reverse=True))
    + r")(?:하였음|했음|함|되었음|됐음|됨)$"
)
_COPULA_END = re.compile(
    r"(핵심|대상|과제|한계|특징|목적|목표|결과|향방|단계|조건|사례|근거|문제|관건|목표점|관점|방법|과정|"
    r"요인|영향|기준|발견|방식|장점|단점|강점|약점|제약|차이|연구|전략|기술|모델|접근법|미해결|추세|"
    r"경향|현상|의미|성과|수준|중심|구조|상황|사실|배경|초점|관심사|공통점|도구|개발|방향|"
    r"별론|증거|상태|성격|등|시도|여부|주제|유형|역할|이유|비중|제안|지표|변화|평가|현실|해법|우선순위|"
    r"프레임워크|가설|시스템|벤치마크|요소|플랫폼|출발점|접점|차이점|특이점|예외|결론|분야|영역|"
    r"기여|변수|원리|법칙|이론|절차|기법|수단|성능|위험|핵심어|자료|정보|주장|문헌|논문|효과|"
    r"과학자|연구자|기관|공동체|실험|검증|평가법|비교|프로그램|데이터|코드|베이스|에이전트|모형|체계|"
    r"책임|프레임|게임|포함|[A-Za-z][A-Za-z0-9_+-]*|[’”」』)]|"
    r"\d+(?:\.\d+)?(?:편|명|건|개|배|년|%))(?:임|이었음|였음)$"
)


def report_phrase(text):
    """Prefer a noun phrase for Hancom; preserve modal, negative and uncertain readings."""
    text = nominal(text)
    for suffix, ending in (
        ("가 필요한 것으로 보임", "의 필요성 시사"),
        ("이 필요한 것으로 보임", "의 필요성 시사"),
        ("일 가능성이 있음", "일 가능성"),
        ("제한적임", "제한적 수준"),
        ("가능성이 있음", "가능성"),
        ("가능함", "가능"),
        ("것을 목표로 함", "것이 목표"),
        ("하려고 함", "하려는 시도"),
        ("하려 함", "하려는 시도"),
        ("하려는 것임", "하려는 목적"),
        ("해야 함", "할 필요"),
        ("되어야 함", "될 필요"),
        ("어야 함", "어야 할 필요"),
        ("아야 함", "아야 할 필요"),
        ("하는 중임", "하는 단계"),
        ("점도 중요함", "점도 중요"),
        ("시급함", "시급"),
        ("중요함", "중요"),
        ("흐름을 동시에 보임", "흐름도 관찰"),
        ("을 목표로 함", "이 목표"),
        ("를 목표로 함", "가 목표"),
        ("역할을 했음", "역할 수행"),
        ("역할을 함", "역할 수행"),
        ("을 가능하게 함", "이 가능"),
        ("를 가능하게 함", "가 가능"),
        ("할 필요가 있음", "할 필요"),
        ("필수적임", "필수"),
        ("필수임", "필수"),
        ("이 필요함", "이 필요"),
        ("가 필요함", "가 필요"),
    ):
        if text.endswith(suffix):
            return text[: -len(suffix)] + ending
    # '결과를 보임' reports a finding, while '가능해 보임' is tentative.
    text = re.sub(r"(을|를) 보(?:임|였음)$", r"\1 제시", text)
    text = re.sub(r"려 (?:함|했음)$", "려는 시도", text)
    text = re.sub(r"(정확도|효율|성능|질|정밀도)[을를] (?:높임|높였음)$", r"\1 향상", text)
    text = re.sub(r"(비용|가능성|시간|오차|위험)[을를] (?:줄임|줄였음)$", r"\1 감소", text)
    text = re.sub(r"(확인|검증|분석|평가)하는 것임$", r"\1", text)
    return _COPULA_END.sub(r"\1", _ACTION_END.sub(r"\1", text))
