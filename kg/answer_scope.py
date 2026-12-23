"""Describe the actual search pool and evidence of a completed KG answer."""


def _label(context):
    if context.get("landscape_label"):
        return context["landscape_label"]
    parts = [context.get("filter_label") or "전체 KG"]
    if context.get("selected_fields"):
        parts.append(", ".join(context["selected_fields"]))
    if context.get("cutoff_year"):
        parts.append(f"과거 자료는 {context['cutoff_year'] - 1}년까지")
    years = context.get("filter_years")
    if years:
        span = "·".join(years)
        if len(years) >= 3 and int(years[-1]) - int(years[0]) == len(years) - 1:
            span = f"{years[0]}~{years[-1]}"
        parts.append(span + "년")
    elif years == []:
        parts.append("수록 연도 미확인")
    parts.extend([context.get("period_basis"), context.get("filter_venue"), context.get("filter_track"),
                  *context.get("filter_countries", ()), context.get("institution")])
    return " · ".join(filter(None, parts))


def describe(context, citations):
    """Return only public labels and counts, never query text or review passages.

    The displayed graph is a view, not the search pool. 'matched_count' can
    include non-paper nodes in general retrieval; interpret it by route only.
    """
    route = context.get("retrieval")
    matched = context.get("matched_count")
    counts, exclusions = [], []
    # A direct table can cite papers absent from the narrative. Count each
    # referenced paper node once, excluding aggregates and non-paper nodes.
    papers = {item["node_id"] for item in citations if item.get("kind") == "paper" and item.get("node_id")}

    def add(label, count):
        if type(count) is int and count >= 0:
            counts.append(dict(label=label, count=count))

    def excluded(label, count):
        if count > 0:
            exclusions.append(f"{label} {count:,}편")

    # Inquiries apply time constraints *after* reading the collection. In
    # contrast, general and discovery routes project the graph by year first.
    inquiries = {"method", "transfer", "contrast", "year", "ranking"}
    before_period = (route in inquiries | {"institution-survey", "year-contrast", "research-landscape"}
                     and "filter_years" in context)
    add("기간 적용 전" if before_period else "검색 범위", context.get("paper_count"))
    screening = context.get("screening", {})
    listed = context.get("listed_exclusions", {}) if route == "topic-contrast" else {}
    for reason, count in screening.items():
        if reason == "candidates":
            continue
        meeting = listed.get(reason, 0)
        if 0 < meeting < count:
            excluded(f"학회 자료 · {reason}", meeting)
            excluded(f"과거 자료 · {reason}", count - meeting)
        else:
            excluded(reason, count)

    if route == "original-passages":
        add("검토 후보", context.get("reviewed_candidates"))
        add("원문 검색", context.get("original_count"))
        exclusions.append("최대 12편의 본문 앞 100만 자에서 논문별 관련 문장 1개씩, 최대 5편을 표시합니다.")
    elif route in {"paper-recall", "method-examples"}:
        add("검토 후보", context.get("reviewed_candidates"))
        if matched != len(papers):
            add("선정", matched)
    elif route in {"topic-contrast", "year-contrast"}:
        add("비교 대상", matched)
        if route == "topic-contrast":
            for name, count in context.get("listed_categories", {}).items():
                add(f"첨부 분류 {name}", count)
            for label, count in zip(("학회 발표", "과거 자료"), context.get("comparison_counts", ())):
                add(label, count)
        else:
            for year, count in context.get("year_counts", {}).items():
                add(year + "년", count)
    elif route == "paper-comparison":
        if not context.get("comparison_error"):
            add("비교 대상", context.get("retrieved_nodes"))
        if context.get("qualified_comparison"):
            exclusions.append("기관명을 지정한 논문은 해당 기관 또는 산하 기관의 소속 근거가 있어야 비교합니다.")
        if context.get("unconfirmed_institutions"):
            exclusions.append("두 논문 중 한쪽이라도 소속 근거가 부족한 기관은 공통 기관에서 제외합니다.")
    elif route == "opportunities":
        add("고유 연구", context.get("work_count"))
        add("직접 소속", matched)
        if "paper_count" in context and "work_count" in context:
            excluded("블로그·중복 판본", context["paper_count"] - context["work_count"])
        exclusions.append("인접 분야 내 비중이 25%를 넘거나 기관 소속 논문의 리뷰에서 한계를 확인하지 못한 주제는 제외합니다.")
    elif route in inquiries:
        if matched is not None:
            add("주제 일치" if route == "ranking" else "고유 후보", matched + context.get("donor_count", 0))
        if route == "ranking" and "ranking_count" in context:
            total = context["ranking_count"]
            add("순위 집계", total)
            excluded("대상 기관 소속 미확인", matched - total)
        else:
            add("분석 근거로 선별", context.get("retrieved_nodes"))
            if route in {"method", "transfer"} and matched is not None and "retrieved_nodes" in context:
                excluded("리뷰 미확인 또는 대표 근거 미선정",
                         matched + context.get("donor_count", 0) - context["retrieved_nodes"])
        if not screening:
            exclusions.append("블로그와 중복 판본은 후보에서 제외합니다.")
        if context.get("scope_condition"):
            exclusions.append(context["scope_condition"])
    elif route == "research-landscape":
        add("후보", screening.get("candidates"))
        add("분류 대상", matched)
        add("상세 검토", context.get("retrieved_nodes"))
    elif route == "institution-survey" and "institution_papers" in context:
        excluded("소속 미확인", context["affiliation_candidates"] - context["institution_papers"])
        add("소속 확인", context["institution_papers"])
        add("후보 논문", matched)
        if "author_linked_count" in context:
            add("저자 소속 연결", context["author_linked_count"])
            excluded("저자 소속 미연결", matched - context["author_linked_count"])
        add("대표 논문", context.get("retrieved_nodes"))
    elif route == "registry-count":
        add("고유 연구", context.get("unique_works"))

    if papers:
        add("근거 논문", len(papers))
    return dict(label=_label(context), counts=counts, exclusions=exclusions)
