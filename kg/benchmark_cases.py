"""Build private, reproducible Korean gold cases from independent primary inputs.

This module has no dependency on KG code, generated views, search or ranking.
Queries and excerpts containing local data stay in the private output file.
"""
from collections import Counter, defaultdict
from contextlib import closing
from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path
import re
import sqlite3


# Each range is inclusive. Topic tags specify a union of registry entries.
COUNTS = [
    ("", 2024, 2024, "2024년 발표된 등록 논문은 몇 편이야?"),
    ("", 2022, 2023, "2022~2023년 두 해를 합치면 등록 논문 수가 어떻게 돼?"),
    ("", 2021, 2024, "2021년부터 2024년까지 출판된 등록 논문은 모두 몇 건인가요?"),
    ("", 2025, 2025, "등록 논문 중 출판 연도가 2025년인 것만 세 줘."),
    ("", 2026, 2026, "2026년에 나온 등록 논문 수를 알려줘."),
    ("", 2018, 2020, "2018–2020년 등록 논문을 합산하면 총 몇 편이야?"),
    ("scisci", 2023, 2025, "2023년부터 2025년까지 등록 논문 수를 알려줘."),
    ("ai4s", 2024, 2024, "등록 논문 가운데 2024년 출판분은 몇 편인가요?"),
    ("humanoid", 2025, 2026, "2025~2026년에 발표된 등록 논문의 총수는?"),
    ("physical-ai", 2023, 2024, "2023년에서 2024년까지 등록 논문이 얼마나 되지?"),
    ("smart-laboratory", 2025, 2025, "2025년 등록 논문만 세면 몇 편이야?"),
    ("ai-literacy", 2022, 2022, "2022년 출판된 등록 논문은 몇 편이지? 없으면 0으로 표시해 줘."),
    ("ai4s-icml2026", 2026, 2026, "출판 연도 2026년 기준 등록 논문 건수를 구해 줘."),
    ("ai4s-neurips2026", 2025, 2025, "2025년에 출판된 등록 논문은 총 몇 건이야?"),
    ("scisci", 2000, 2010, "2000~2010년 등록 논문 수가 궁금해."),
    ("ai4s", 2023, 2025, "2023년부터 2025년까지 등록 논문을 합계로 알려 주세요."),
    ("physical-ai humanoid", 2025, 2025, "두 토픽 중 하나라도 속한 2025년 등록 논문은 총 몇 편이야? 같은 항목은 한 번만 세 줘."),
    ("scisci ai4s", 2024, 2024, "2024년 등록 논문 수를 두 토픽의 합집합으로 세 줘."),
    ("ai4s-icml2026 ai4s-neurips2026", 2026, 2026, "둘 중 한 곳 이상에 속한 등록 논문 중 2026년 출판된 것은 몇 편이야?"),
    ("generative-ai", None, None, "이 토픽의 전체 등록 논문 수는?"),
    ("smart-laboratory", None, None, "전 기간의 등록 논문이 모두 몇 건이야?"),
    ("humanoid", None, None, "발표 연도에 관계없이 이 토픽의 등록 논문은 몇 편인가요?"),
    ("ai-literacy generative-ai", None, None, "두 토픽을 합쳐서 같은 항목은 한 번만 세면 등록 논문이 몇 편이야?"),
    ("scisci", None, None, "이 분야에 등록 논문이 모두 몇 편 있는지 알려 줘."),
]

# Open questions have illustrative sources, never an exhaustive relevance list.
OPEN = [
    ("protein design", "단백질 설계에서 어떤 접근을 시도할 수 있을까? 서로 다른 논문 두 편에서 방법을 하나씩 뽑아 줘."),
    ("robot learning", "로봇 학습 연구를 시작한다면 어떤 방법을 눈여겨볼까? 두 연구의 접근을 설명해 줘."),
    ("scientific discovery", "과학적 발견을 도우려는 연구 두 편은 문제를 어떻게 풀었어?"),
    ("peer review", "동료 심사를 연구하고 싶어. peer review 논문 두 편의 분석 방법을 소개해 줘."),
    ("language models", "언어 모델 연구에서 서로 다른 방법을 쓴 논문 두 편을 골라 아이디어를 정리해 줘."),
    ("diffusion models", "확산 모델을 실제 문제에 적용한 사례가 있을까? 두 논문의 방법을 각각 소개해 줘."),
    ("molecular generation", "분자 생성 연구에서는 어떤 방법들이 쓰여? 사례 두 가지를 출처와 연결해 줘."),
    ("self-driving lab", "자율 실험실을 다룬 논문 두 편을 찾아서 각 연구의 접근법을 알려 줘."),
]

COMPARE = [
    ("graph neural", "그래프 신경망을 활용한 두 연구의 방법을 비교해 줘."),
    ("benchmark", "두 벤치마크 논문의 평가 방식은 어떻게 다른가요?"),
    ("reasoning", "추론을 다룬 두 논문이 사용한 접근을 나란히 설명해 줘."),
    ("robot", "두 로봇 논문에서 쓴 방법을 각각 알려주고 차이를 짚어 줘."),
    ("scientific", "이 두 과학 연구의 방법론을 대조해 주세요."),
    ("optimization", "두 연구에서 최적화 문제를 어떻게 다뤘는지 비교해 줘."),
    ("prediction", "두 논문이 예측 문제를 다룬 방식을 비교해 줄래?"),
    ("reinforcement learning", "강화학습을 다룬 두 논문의 방법을 하나씩 뽑아 비교해 줘."),
]

CROSS = [
    ("ai4s-icml2026", "ai4s-neurips2026", "protein", "단백질"),
    ("ai4s-icml2026", "ai4s-neurips2026", "graph", "그래프"),
    ("ai4s-icml2026", "ai4s-neurips2026", "molecul", "분자"),
    ("ai4s-icml2026", "ai4s-neurips2026", "reasoning", "추론"),
    ("humanoid", "physical-ai", "robot", "로봇"),
    ("humanoid", "physical-ai", "control", "제어"),
    ("ai4s", "scisci", "scientific", "과학"),
    ("ai4s", "scisci", "language model", "언어 모델"),
]


def digest(value):
    return sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def _year(raw):
    date = str(raw or "").strip().partition("T")[0]
    if re.fullmatch(r"\d{4}", date):
        return date if int(date) else ""
    for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%Y.%m.%d", "%m/%d/%Y", "%B %d, %Y",
                "%Y.%m", "%Y-%m", "%m/%Y"):
        try:
            return str(datetime.strptime(date, fmt).year)
        except ValueError:
            continue
    return ""


def records(folder, database):
    raw = (folder / "_papers_index.json").read_bytes()
    rows = json.loads(raw)
    if len({r["slug"] for r in rows}) != len(rows):
        raise ValueError("duplicate registry slug")
    # Do not read a stale immutable SQLite image while ingestion is in progress.
    wal = Path(str(database) + "-wal")
    if wal.exists() and wal.stat().st_size:
        raise ValueError("bibliography has pending WAL entries; use a consistent SQLite copy")
    with closing(sqlite3.connect(database.resolve().as_uri() + "?mode=ro&immutable=1", uri=True)) as conn:
        data = conn.execute("""
            SELECT p.slug, p.publication_date, p.doi, a.display_name
            FROM papers p LEFT JOIN paper_authors pa
            ON p.paper_id=pa.paper_id AND pa.author_order=1
            LEFT JOIN authors a ON pa.author_id=a.author_id
            ORDER BY p.slug, a.display_name
        """).fetchall()
    meta = {s: (d, doi, author) for s, d, doi, author in data}
    db_occurrences = Counter(s for s, *_ in data)
    papers = {}
    for row in rows:
        slug = row["slug"]
        date, doi, author = meta.get(slug, ("", "", ""))
        names = row.get("authors") or []
        papers[slug] = dict(
            title=row["title"], topics=row.get("topics") or [],
            year=_year(date) or _year(row.get("date")),
            author=author if author and names and author == names[0] and db_occurrences[slug] == 1 else "",
            doi=doi if doi and row.get("doi_status") == "verified" and doi == row.get("doi") else "",
        )
    return papers, dict(registrations=len(rows), index_sha256=sha256(raw).hexdigest(),
                        bibliography_rows_sha256=digest(data))


def review_quote(folder, slug, section):
    if Path(slug).name != slug or slug in ("", ".", ".."):
        return None
    path = folder / slug / "review.md"
    if not path.resolve().is_relative_to(folder.resolve()) or not path.is_file():
        return None
    inside = False
    fallback = None
    for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if line.lstrip().startswith("#"):
            if line.startswith("### ") and inside and section == "How":
                # A Methods subsection can describe a stage of the workflow.
                inside = not re.search(r"개인|메모|아티팩트|관련 논문|artifacts?|notes?|related", line, re.I)
            else:
                inside = line.startswith("## ") and line[3:].strip().startswith(section)
            continue
        quote = re.sub(r"^(?:[-*] |\d+[.)]\s+)", "", line.strip())
        if (inside and 35 <= len(quote) and re.search("[가-힣]", quote)
                and not quote.startswith(("!", "|", "#", "*Fig", ">"))
                and not re.fullmatch(r"\*\*[^*]+\*\*[:：]?", quote)
                and not re.search(r"해당 내용 없음|https?://|zotero:|/Users/|[<>]|\[\[|@", quote, re.I)):
            if len(quote) <= 280:
                return dict(slug=slug, field="review.md", section=section, line=n, quote=quote)
            # Prefer a short complete line, then complete sentences from a long
            # paragraph. A nested Data Artifacts heading ends the main section.
            stop = max((m.end() for m in re.finditer(r"[.!?](?=\s)", quote) if m.end() <= 280), default=0)
            if fallback is None and stop >= 35:
                fallback = dict(slug=slug, field="review.md", section=section, line=n, quote=quote[:stop])
    return fallback


def aggregate_cases(papers):
    topics = {t for p in papers.values() for t in p["topics"]}
    for tags, start, end, question in COUNTS:
        selected = tags.split()
        if not set(selected) <= topics:
            raise ValueError(f"unknown benchmark topic in {tags}")
        years = [str(i) for i in range(start, end + 1)] if start else []
        eligible = sorted(s for s, p in papers.items()
                          if (not selected or set(selected).intersection(p["topics"]))
                          and (not years or p["year"] in years))
        yield dict(question="".join(f"#{t} " for t in selected) + question,
                   expected=dict(count=len(eligible), population_sha256=digest(eligible),
                                 conditions=dict(topics=selected, years=years), slugs=[],
                                 evidence=[], rubric="출판 연도와 토픽 합집합에 속한 등록 항목을 slug별로 한 번 센다."))


def generate(folder, database, seed=41):
    papers, inputs = records(folder, database)
    used = set()
    groups = defaultdict(list)
    titles = Counter(p["title"].casefold() for p in papers.values())
    dois = Counter(p["doi"] for p in papers.values())

    def pick(term="", field="How", topic="", exclude=""):
        eligible = [s for s, p in papers.items() if s not in used and term in p["title"].casefold()
                    and (not topic or topic in p["topics"]) and exclude not in p["topics"]
                    and titles[p["title"].casefold()] == 1 and 20 < len(p["title"]) < 150
                    and not re.search(r"(?:19|20)\d\d|[#@<>]|https?://", p["title"])]
        for slug in sorted(eligible, key=lambda s: digest([seed, term, field, topic, s])):
            p = papers[slug]
            if field in ("author", "doi"):
                if not p[field] or (field == "doi" and dois[p[field]] != 1):
                    continue
                ref = dict(slug=slug, field="authors[0]" if field == "author" else "doi", quote=p[field])
            else:
                ref = review_quote(folder, slug, field)
            if ref:
                used.add(slug)
                return p["title"], ref
        raise ValueError(f"no independent eligible example for {term}/{field}/{topic}")

    def case(task, question, refs, rubric, topics=()):
        groups[task].append(dict(question=question, expected=dict(
            slugs=[r["slug"] for r in refs], evidence=refs, rubric=rubric,
            conditions=dict(topics=list(topics), years=[]), illustrative=task == "exploratory")))

    for term, question in OPEN:
        examples = [pick(term)[1] for _ in range(2)]
        case("exploratory", question, examples,
             "서로 다른 관련 논문 두 편에서 방법을 하나씩 인용하고 출처를 구분한다. 동등한 다른 사례도 인정한다.")
    for t1, t2, term, subject in CROSS:
        a, x = pick(term, "Achievement", t1, t2)
        b, y = pick(term, "Achievement", t2, t1)
        case("cross_topic", f"#{t1} #{t2} {subject} 관련 논문 ‘{a}’와 ‘{b}’의 성과를 토픽별로 하나씩 정리해 줘.",
             [x, y], f"첫 논문은 {t1}, 두 번째는 {t2}에 연결해 각 성과를 구분한다.", [t1, t2])
    for term, question in COMPARE:
        a, x = pick(term)
        b, y = pick(term)
        case("comparison", f"‘{a}’와 ‘{b}’ {question}", [x, y], "두 논문의 방법을 각각 근거와 연결하고 차이를 설명한다.")
    for task, field, prompts in [
        ("lookup", "doi", ["‘{}’ 논문의 DOI가 필요해.", "‘{}’의 DOI를 참고문헌에 넣을 수 있게 알려 줘."]),
        ("author", "author", ["‘{}’의 첫 번째 저자는 누구야?", "‘{}’ 논문에서 맨 앞에 이름이 올라간 연구자가 궁금해."]),
        ("method", "How", ["‘{}’ 논문은 문제를 어떻게 풀었어?", "‘{}’에서 쓴 핵심 기법을 근거와 같이 설명해 줘.",
                           "‘{}’에서 제안한 접근을 한 문단으로 요약해 줘.", "‘{}’의 연구 방법을 알려줘."]),
        ("limitation", "Limitation", ["‘{}’ 연구의 한계나 후속 과제가 뭘까?", "‘{}’의 한계와 향후 과제 중 하나를 알려 줘.",
                                      "‘{}’에서 더 검증할 부분이 있어?", "‘{}’의 한계 또는 향후 연구 방향을 정리해 줘."]),
    ]:
        for i in range(16 if task == "lookup" else 12):
            title, ref = pick(field=field)
            question = prompts[i % len(prompts)].format(title)
            if task == "lookup" and i >= 8:
                question = f"DOI {ref['quote']} 에 해당하는 논문 제목을 찾아 줘."
                ref.update(field="title", quote=title)
            case(task, question, [ref], "지정 논문에서 확인한 항목을 출처와 함께 제시한다.")
    groups["aggregate"] = list(aggregate_cases(papers))
    cases = []
    for task, group in groups.items():
        for i, item in enumerate(sorted(group, key=lambda q: digest([seed, q["question"]]))):
            split = "dev" if i % 2 == 0 else "heldout"
            cases.append(dict(id=f"{task}-{i + 1:02}", task=task, split=split, scope={}, **item))
    partial_questions(cases, papers)
    return dict(schema_version=1, seed=seed, inputs=inputs,
                cases=sorted(cases, key=lambda q: digest([seed, q["id"]])))


# Editorial questions about recognizable problems, not generated from a result
# ranking. The English word or phrase must occur uniquely in the title index
# after applying only the author and year clues explicitly given in the question.
# No registry slugs, full titles, author names or review excerpts are stored here.
PROMPTS = {
    "author": [
        ("treatment allocations", "{year}년 불완전한 식별 조건에서 치료 배정을 다룬 논문을 찾고 있어. 제목에 {term}가 나오는데 첫 저자가 누구였지?"),
        ("LLM Swarms", "여러 언어 모델 사이의 정보 흐름을 분석한 {term} 연구의 제1저자를 알려줘."),
        ("risk-aware", "{year}년 {term} 과학 발견 에이전트 연구에서 첫 저자는 누구야?"),
        ("authorization benchmark", "에이전트가 어떤 행동을 해도 되는지 문맥에 맞춰 평가한 {term} 논문의 첫 저자는?"),
        ("hands-on lab", "{year}년 LLM 평가의 신뢰성을 가르치는 {term} 논문에서 첫 번째 저자 이름을 찾아 줘."),
        ("hierarchical tokenization", "시계열 생성에 {term} 기법을 적용한 연구에서 누가 첫 저자로 나와?"),
        ("virtual standardized patients", "가상 표준 환자를 여러 평가자가 채점한 {term} 논문은 누구를 제1저자로 인용해야 할까?"),
        ("MRI morphometry", "{term} 처리 방식에 따라 과학적 결론이 안정적인지 평가한 논문의 첫 저자는?"),
        ("stepwise language feedback", "LLM 추론을 도울 {term} 방법을 제시한 논문 첫 저자 좀 찾아줘."),
        ("world-grounded", "{year}년 {term} 이미지 합성 에이전트 논문을 쓴 첫 저자가 궁금해."),
        ("verify, not judge", "AI가 과학 연구를 판정하기보다 검증해야 한다는 {term} 입장문의 대표 인용에 쓸 첫 저자 이름은?"),
        ("lie algebra convolutional", "{year}년 {term} 네트워크로 대칭을 발견하는 연구의 첫 저자가 누구였지?"),
    ],
    "method": [
        ("PDE-constrained", "{year}년 {author}의 {term} 생성 연구에서 확산 모델을 어떻게 증류했어?"),
        ("handwritten college", "{author}의 {term} 수학 채점 논문이 평가에 사용한 데이터나 절차를 하나만 설명해 줘."),
        ("semi-separable", "편미분방정식을 푸는 {term} 신경망 연구는 어떤 구조를 이용해?"),
        ("atomic trajectory", "생체 분자의 움직임을 상태공간 모형으로 설명하는 {term} 연구에서 핵심 접근을 짚어 줘."),
        ("agent rosetta", "단백질 설계를 맡긴 {term} 사례에서는 어떤 방식으로 문제를 풀었지?"),
        ("pre-training gradients", "{author}의 점진적 미세 조정 연구를 읽고 싶어. {term}를 다룬 그 논문은 과제를 어떻게 설정했어?"),
        ("mutation proposal", "{year}년 {author}의 단백질 공학 논문에서 {term} 모델은 정렬 정보를 어떻게 활용해?"),
        ("physical laws discovery", "{year}년 {author}의 {term} 연구에서 에이전트가 물리 법칙 발견에 접근한 방법을 알려줘."),
        ("semiconductor interfaces", "반도체 계면 분자동역학에 모델 증류를 적용한 {term} 논문의 방법 하나만 근거와 함께 뽑아 줘."),
        ("Nalimov", "{year}년에 폴란드 과학학과 {term}을 조명한 연구는 어떤 자료를 분석했어?"),
        ("semantic augmentations", "{author}의 로봇 조작 연구에서 {term} 방식은 훈련 데이터를 어떻게 바꿔?"),
        ("auto-generated science", "과학 질의응답 자료를 자동으로 만드는 {term} 논문의 데이터 생성 절차를 설명해 줘."),
    ],
    "limitation": [
        ("bimanual manipulation benchmark", "양손 조작 평가용 {term} 연구의 한계를 리뷰에서 한 가지 찾아 줘."),
        ("functional score tests", "{author}의 {term} 조기 종료 기법을 쓸 때 주의할 점은 뭐야?"),
        ("smart contract decompilers", "LLM으로 스마트 계약을 역컴파일하는 {term} 평가 결과를 일반화하기 어려운 이유가 있을까?"),
        ("simulated clinical episodes", "의사 에이전트의 변화 과정을 다룬 {term} 연구에서 리뷰만으로 판단하기 어려운 부분이 뭐야?"),
        ("communication erases", "{year}년 {author}의 다중 에이전트 소통 연구가 궁금해. {term}라는 문구가 제목에 나오는 논문의 제약은?"),
        ("precipitation nowcasting", "물리 정보를 활용한 {author}의 {term} 연구에서 남은 검증 과제를 알려 줘."),
        ("sleep foundation model", "거시·미시 구조를 통합하는 {term} 논문의 리뷰에서 파악하기 어려운 세부사항이 뭐야?"),
        ("harness-aware", "에이전트 추론을 {term} 방식으로 평가한 논문에서 어떤 한계가 지적됐어?"),
        ("certified counterexample", "형식 수학에서 {term} 탐색을 시도한 논문이 남긴 과제는?"),
        ("compact binary coalescence", "딥러닝으로 중력파를 찾는 {author}의 {term} 연구에서 실험 범위에 한계가 있었어?"),
        ("adjoint matching", "{year}년 {author}가 재료 발견에 {term}을 활용한 논문에 대해 리뷰가 지적한 한계는?"),
        ("budget-aware LLM", "의료 지식그래프에서 근거를 탐색하는 {term} 논문에서 더 검증할 점을 알려 줘."),
    ],
}


def partial_questions(cases, papers):
    titles = {s: p["title"].casefold() for s, p in papers.items()}
    for c in cases:
        expected = c["expected"]
        if c["task"] not in PROMPTS:
            continue
        slug, = expected["slugs"]
        paper = papers[slug]
        for term, prompt in PROMPTS[c["task"]]:
            if term.casefold() not in titles[slug] or term.casefold() == titles[slug]:
                continue
            needs_author = "{author}" in prompt
            needs_year = "{year}" in prompt
            if (needs_author and not paper["author"]) or (needs_year and not paper["year"]):
                continue
            matches = [s for s, title in titles.items() if term.casefold() in title
                       and (not needs_year or papers[s]["year"] == paper["year"])
                       and (not needs_author or papers[s]["author"] == paper["author"])]
            if matches != [slug]:
                continue
            c["question"] = prompt.format(term=term, **paper)
            expected["clues"] = dict(title_fragment=term)
            if needs_year:
                expected["conditions"]["years"] = [paper["year"]]
            if needs_author:
                expected["clues"]["first_author"] = paper["author"]
            break
