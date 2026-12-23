"""Local research planning from paper affiliations, topic frequencies and review caveats."""
from __future__ import annotations

from collections import defaultdict
import re

if __package__:
    from . import affiliations, institutions, period, research, works
else:
    import affiliations, institutions, period, research, works


# An acronym is a query alias, never evidence of affiliation. Keep KIST and KAIST
# separate even in a view that contains only one of the two institutions.
_KOREAN = (
    ("KIST", "한국과학기술연구원", "Korea Institute of Science and Technology", "05kzfa883"),
    ("KAIST", "한국과학기술원", "Korea Advanced Institute of Science and Technology", "05apxxy63"),
)
_GAP = re.compile(
    r"연구\s*(?:공백|기회|틈새)|미개척|미연구|미진한\s*연구|"
    r"(?:덜|드물게|적게)\s*연구|"
    r"연구(?:가|는|도)?\s*(?:아직\s*)?(?:충분히?\s*|많이\s*)?(?:덜|적은|적지만|부족|드문|미흡|미진|없|(?:되|하)지\s*않|안\s*된)|"
    r"유망한?\s*(?:연구|주제|분야)")
# Only accept a general planning request. Leave additional restrictions such
# as a technique, a researcher, another institution or a comparison intact.
_GENERAL = re.compile(
    r"아직|충분히|충분하지|않았으면서|않으면서|않았지만|않은|덜|별로|드물게|많이|적게|안|"
    r"공백|틈새|미개척|미연구|기회|유망|미흡|미진|연구|분야|주제|과제|기획|소장|자료|논문|"
    r"강점|역량|활용|살릴|가능성|도전|잘할|잘|할|새로운|새로|찾아|추천|제안|알려|보여|"
    r"무엇|어디|어떤|뭐|얼마나|있을|있는|있나|적은|적지만|부족|드문|없는|되지|되었|"
    r"해주세요|주세요|해줘|줘|인가요|일까|일지|인지|있|을|를|이|가|은|는|에|서|의|수|만|와|과|"
    r"하|해|한|고|도|된|면서|지만|까요|까|요|나|지|좀|중|내|로|으로|\s+")


def _resolve(view, question, context):
    if not _GAP.search(question):
        return None
    if period.YEAR.search(question) or period.RECENT.search(question):
        if not context.get("filter_years"):
            return None
        question = period.subject(question)
    text = institutions.normalize(question)
    directory = institutions.Directory(view)
    for short, korean, full, ror in _KOREAN:
        names = (short.lower(), korean, full.lower())
        alias = re.compile(r"(?<!\w)(?:" + "|".join(names) + r")(?=\s|$|이|가|의|에서|은|는)")
        tail, mentions = alias.subn(" ", text)
        if not mentions:
            continue
        if _GENERAL.sub("", tail):
            return None
        identity = ("ror", ror)
        if identity not in directory.members:
            # Legacy collections may carry only a name. Do not guess among
            # namesakes or contradict a different country or ROR.
            options = {i for name in names for i in directory.by_name.get(name, ())}
            if len(options) != 1:
                return f"{korean}({short})", ()
            identity, = options
            if identity[0] == "ror" or (not directory.country.get(identity) and
                                        institutions.normalize(directory.names[identity]) == short.lower()):
                return f"{korean}({short})", ()
        if directory.country.get(identity) not in (None, "South Korea"):
            return f"{korean}({short})", ()
        return f"{korean}({short})", directory.members.get(identity, ())
    text = re.sub(r"(?<=\w)(?:에서는|에서|이|가|의|은|는)(?= |$)", "", text)
    match = directory.resolve(text, None, research.NOISE, named_only=True)
    if match and match[1] and not _GENERAL.sub("", match[2]):
        return match[:2]
    return None


# Compare each narrow expression with its own broader literature. These
# prompts describe checks to try, never findings or a model's predictions.
def _terms(pattern):
    return re.compile(r"(?<![a-z])(?:" + pattern + r")(?![a-z])", re.I)


_TOPICS = (
    ("단백질", _terms(r"proteins?|단백질"),
     "단백질의 여러 구조 상태", _terms(r"multi[- ]state|conformational (?:change|ensemble|state)s?|다중\s*상태|구조\s*상태"),
     "구조 변화 유형에 따라 예측 모델의 순위가 달라질 수 있습니다.",
     "공개 벤치마크의 기존 평가 결과를 구조 변화 유형별로 나눠 모델 순위와 표본 수를 비교해 보세요."),
    ("분자 동역학·전지 소재", _terms(r"molecular dynamics|분자\s*동역학|전해질|electrolytes?|batter(?:y|ies)|배터리|전지\s*소재"),
     "이온 수송과 전도", _terms(r"ion(?:ic)? (?:transport|conductivity|diffusion)|이온\s*(?:수송|전도|확산)"),
     "학습에 없던 이온 종류에서는 수송 특성의 예측 오차가 커질 수 있습니다.",
     "공개 자료에서 이온 종류를 통째로 제외한 평가와 무작위 분할 평가의 평균 절대 오차를 비교해 보세요."),
    ("과학 연구 자동화·실험 설계", _terms(r"과학적\s*발견|실험\s*설계|과학\s*연구\s*자동화|자율\s*실험실|실험실\s*자동화|"
                              r"scientific discovery|experimental design|ai scientists?|scientific agents?|"
                              r"(?:self[- ]driving|autonomous) lab(?:orator(?:y|ies)|s)?"),
     "자율 실험실", _terms(r"self[- ]driving lab(?:orator(?:y|ies)|s)?|autonomous lab(?:orator(?:y|ies)|s)?|자율\s*실험실|실험실\s*자동화"),
     "플랫폼별 기록 형식 차이가 실험 결과 비교를 어렵게 만들 수 있습니다.",
     "공개된 플랫폼별 기록에서 조건과 실패 이력을 같은 항목으로 정리하고 누락률을 비교해 보세요."),
    ("날씨·기후", _terms(r"weather|climate|기상|기후|날씨"),
     "극한 기상 예측", _terms(r"extreme (?:weather|events?|precipitation)|폭염|집중\s*호우|극한\s*기상"),
     "평상시의 예측 성능이 극한 상황에서 유지되지 않을 수 있습니다.",
     "같은 지역과 예측 시간을 고정하고 과거 극한 사례와 평상시의 예측 오차를 비교해 보세요."),
    ("로봇", _terms(r"robot(?:s|ic|ics)?|로봇"),
     "모의 환경에서 실제 로봇으로의 전이", _terms(r"sim[- ]?2[- ]?real|sim[- ]to[- ]real|시뮬레이션에서\s*실제\s*로봇"),
     "모의 환경의 성공률이 실제 환경을 과대평가할 수 있습니다.",
     "동일 과제를 다룬 공개 평가 기록을 짝지어 두 환경의 성공률 차이를 확인해 보세요."),
    ("언어 모델", _terms(r"language models?|llms?|언어\s*모델"),
     "언어 모델의 신뢰도 보정", _terms(r"confidence calibration|overconfidence|신뢰도\s*보정|과신"),
     "새로운 질문 유형에서 모델의 확신과 실제 정답률 사이의 차이가 커질 수 있습니다.",
     "공개 문항을 유형별로 분리하고 같은 신뢰도 구간에서 실제 정답률을 비교해 보세요."),
    ("수치 해석·물리 시뮬레이션", _terms(r"pdes?|partial differential|편미분|수치\s*해석|물리\s*시뮬레이션"),
     "수치 해석의 해상도 전이", _terms(r"(?:zero[- ]shot )?super[- ]?resolution|해상도\s*전이|다중\s*해상도"),
     "계산 격자가 달라지면 해의 오차가 커질 수 있습니다.",
     "같은 공개 문제에서 해상도만 달리하고 기준 해와의 상대 오차를 비교해 보세요."),
)


def _caveat(corpus, node):
    text, url = corpus._review(node, (), field="limitation", limit=1800)
    lines = [s.strip() for s in text.splitlines() if 15 <= len(s) <= 230 and not re.search(r"\[[GS]\d+\]", s)]
    if lines:
        return max(lines, key=lambda s: bool(re.search(r"일반화|재현성|검증|추가 평가|표본", s))), url
    return None


def _collect(corpus, view, roots):
    """Only the exact paper with both a topic hit and confirmed direct affiliation can support a proposal."""
    nodes = view["nodes"]
    papers = {k: n for k, n in nodes.items() if n["kind"] == "paper"}
    records = research._metadata(corpus.root, {n.get("slug") for n in papers.values()})
    linked = defaultdict(set)
    for org in roots:
        for e in view["adjacent"].get(org, ()):
            if (e["target"] == org and e["relation"] == "affiliated_with" and e["source"] in papers
                    and affiliations.confirmed(e, strict=True)):
                linked[e["source"]].add(nodes[org]["label"])
    all_works, owned = set(), set()
    buckets = [(set(), set(), {}) for _ in _TOPICS]
    for key, node in papers.items():
        if records.get(node.get("slug"), ("", "", ""))[2] == "blogPost":
            continue
        work = works.key(node)
        all_works.add(work)
        if key in linked:
            owned.add(work)
        text = node["label"] + "\n" + node.get("essence", "")[:400]
        for (area, issue, local), (_, broad, _, narrow, _, _) in zip(buckets, _TOPICS):
            if not broad.search(text):
                continue
            area.add(work)
            if narrow.search(text):
                issue.add(work)
                if key in linked:
                    local[key] = work
    candidates = []
    for (area, issue, local), (parent, _, topic, _, idea, check) in zip(buckets, _TOPICS):
        if not local or 4 * len(issue) > len(area):
            continue
        examples = []
        for key in sorted(local):
            node = nodes[key]
            excerpt = _caveat(corpus, node)
            if excerpt:
                commentary = bool(re.search(r"perspective|\breview\b|\bsurvey\b|전망\s*논문|종설", node["label"]+" "+node.get("essence", ""), re.I))
                examples.append((commentary, key, excerpt))
        if examples:
            indirect, key, (quote, url) = min(examples)
            count = len(set(local.values()))
            candidates.append(dict(topic=topic, parent=parent, area=len(area), hits=len(issue), local=count,
                                   key=key, affiliation=", ".join(sorted(linked[key])), indirect=indirect,
                                   quote=quote, url=url, idea=idea, check=check))
    candidates.sort(key=lambda p: (p["indirect"], -p["local"], p["hits"]/p["area"], p["topic"]))
    return len(all_works), len(owned), candidates[:3]


def retrieve(corpus, view, question, context):
    """Return an auditable planning shortlist without invoking a model."""
    match = _resolve(view, question, context)
    if not match:
        return None
    name, roots = match
    total, affiliated, candidates = _collect(corpus, view, roots)
    title = f"{name}의 연구 기회 탐색"
    scope = context.get("filter_label") or "전체 소장 자료"
    basis = (f"{period.describe(context)}{scope}에서 알려진 블로그를 제외한 자료 {total:,}편 중 "
             f"{name}의 직접 소속이 확인된 자료는 {affiliated:,}편입니다. "
             "기관 소속은 해당 논문의 서지·저자 소속 연결로 확인했고, KG에서 같은 연구로 확인된 자료는 한 번만 셌습니다.")
    result = dict(context, retrieval="opportunities", answer_plan=title, institution=name,
                  matched_count=affiliated, work_count=total, opportunity_count=len(candidates))
    sources = [dict(id="G1", title="연구 기회 후보의 선정 기준", text=basis)]
    citations = [dict(id="G1", kind="graph", node_id=None, label=sources[0]["title"], excerpt=basis, in_scope=False)]
    if not candidates:
        reason = ("이 범위에서 기관의 연구 경험을 확인하기 어려워 후보를 제시하지 않습니다." if not affiliated else
                  "소장 자료에서 드물게 나타나고 기관 소속 논문의 리뷰에 한계가 명시된 후보를 찾지 못했습니다.")
        result["direct_answer"] = f"{basis} [G1]\n\n{reason} 연구 공백이나 역량이 없다는 의미는 아닙니다."
        return sources, citations, result

    criteria = (f"미리 정한 {len(_TOPICS)}개 세부 주제와 인접 분야의 표현이 한 자료의 제목과 핵심 요약 앞 400자에 함께 나타나는지 확인했습니다. "
                "인접 분야에서 해당 주제의 비중이 25% 이하이고 기관 논문의 리뷰에 한계가 있는 경우만 골랐습니다. "
                "25%는 탐색을 위한 임의 기준이며 주제 간 중복이 가능합니다. "
                "동향·전망 자료로만 뒷받침된 후보는 뒤에 두고, 기관 관련 편수가 많고 인접 분야 내 비중이 작은 순으로 최대 세 가지를 제시합니다.")
    columns = ["후보 주제", "인접 분야", "주제 / 인접 분야", "주제 / 전체", "기관 내 주제 / 기관 전체"]
    rows, details = [], []
    for candidate in candidates:
        key = candidate["key"]
        node = view["nodes"][key]
        sid = f"G{len(sources)+1}"
        hits, area = candidate["hits"], candidate["area"]
        topic = candidate["topic"]
        cells = [topic, candidate["parent"], f"{hits:,} / {area:,}편 ({100*hits/area:.1f}%)",
                 f"{hits:,} / {total:,}편", f"{candidate['local']:,} / {affiliated:,}편"]
        rows.append(dict(cells=cells, refs=["G1", sid]))
        label = node["label"]
        excerpt = f"논문 소속 · {candidate['affiliation']}\n리뷰 한계 · {candidate['quote']}"
        sources.append(dict(id=sid, title=label, text=label + "\n" + excerpt))
        citations.append(dict(id=sid, label=label, node_id=key, kind="paper", excerpt=excerpt, url=candidate["url"],
                              date=node.get("date", ""), in_scope=key in view["view_nodes"]))
        safe_title = re.sub(r"\[([GS]\d+)\]", r"(\1)", " ".join(label.split()))
        evidence = (f"**{topic}**\n소속 확인 자료 · {safe_title} [{sid}]\n"
                    f"리뷰에 기록된 한계 · {candidate['quote'].removeprefix('- ')} [{sid}]")
        if candidate["indirect"]:
            evidence += "\n이 자료는 동향이나 전망을 다룹니다. 기관의 실제 수행 경험은 별도로 확인해야 합니다."
        details.append(f"{evidence}\n검증할 가설 · {candidate['idea']}\n확인 방법 · {candidate['check']}")

    matrix = "\n".join(" · ".join(row) for row in [columns, *(r["cells"] for r in rows)])
    sources[0]["text"] = citations[0]["excerpt"] = f"{basis}\n{criteria}\n{matrix}"
    result["direct_presentation"] = dict(title=title, columns=columns, rows=rows, figures=[])
    first = candidates[0]
    lead = (f"**핵심 답변**\n{name}에서 먼저 검토할 후보는 **{first['topic']}**입니다. "
            f"소장한 {first['parent']} 관련 자료 {first['area']:,}편 중 {first['hits']:,}편에서 이 주제가 나타났고, "
            f"그중 {first['local']:,}편에서 기관 소속을 확인했습니다. [G1] [G2]\n"
            "소장 자료만으로 세계적인 연구 공백이나 기관의 현재 역량을 단정할 수 없습니다.")
    limits = ("**해석 범위**\n" + basis + " " + criteria + " [G1]\n"
              "자료 수집 편향과 표현 차이가 있어 세계적으로 연구가 부족한지 판단할 수 없습니다. "
              "공동 저자의 소속만으로 기관의 주도적 역할이나 현재 역량을 단정할 수 없습니다. "
              "후속 문헌과 기관의 인력·데이터 보유 현황을 먼저 대조하세요.")
    result["direct_answer"] = "\n\n".join([lead, *details, limits])
    return sources, citations, result
