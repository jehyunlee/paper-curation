"""Compare conference and historical AI-for-science collections on the same basis."""
from collections import Counter, defaultdict
from itertools import product
from math import prod
import re
import unicodedata
from urllib.parse import unquote

if __package__:
    from . import landscape, period, research, works, field_comparison
else:
    import landscape, period, research, works, field_comparison


# Only take over broad questions about the mix of research, never requests
# about a particular method, author, period, metric or an individual paper.
_COMPARISON = re.compile(r"비교|차이|대비|대조|달라|달랐|다른\s*점|다르|구분")
_PAST = re.compile(r"과거|이전|예전|기존")
_GENERAL = re.compile(
    r"무엇|뭐|어떤|어떻|어떻게|무슨|얼마나|어느|있|없|한눈에|두드러|특징|가장|크게|큰|중요|"
    r"주요|핵심|연구|주제|분포|비중|분야|내용|토픽|경향|동향|변화|흐름|발표|수록|등장|"
    r"논문|자료|학회|본회|워크숍|워크샵|소장|수집|출판|게재|보이|점|전체|전반|"
    r"정리|설명|요약|분석|알려|간단|보여|표로|해주세요|주세요|해줘|줘|"
    r"구분|되는|된|되는지|하|해|하는|간|들|을|를|이|가|은|는|와|과|로|도|만|에서|에|의|"
    r"중|내|나|야|요|지|까|인지|까요|나요|어|게|다|고|되|던|한|해선|라|서|니|[\s.,?!:·/，？]+")


def meeting(topic):
    for name in landscape.VENUES:
        match = re.fullmatch(r"(?:ai4s-)?"+re.escape(name)+r"[-_]?((?:19|20)\d\d)", topic, re.I)
        if match:
            return name, int(match[1])
    return None


def _scope(question, topics):
    if (len(topics) != 2 or not landscape.SCIENCE.search(question)
            or not _COMPARISON.search(question) or not _PAST.search(question)
            or period.YEAR.search(question) or period.RECENT.search(question)):
        return None
    tail = _PAST.sub("", _COMPARISON.sub("", landscape.SCIENCE.sub("", question)))
    if _GENERAL.sub("", tail) or ("본회" in question and re.search("워크[숍샵]", question)):
        return None
    meetings = [(topic, *edition) for topic in topics if (edition := meeting(topic))]
    if len(meetings) != 1:
        return None
    tag, venue, year = meetings[0]
    return tag, next(t for t in topics if t != tag), venue, year


def baseline(papers, current, dates, cutoff):
    """Subtract the full focus topic and its versions before any focus-side screening."""
    current_works = {works.key(papers[k]) for k in current}
    counts = Counter()
    prior = {}
    for k, n in papers.items():
        # A node tagged on both sides was already counted in the current pool.
        # Only separately registered versions reduce the combined search pool.
        if k in current:
            continue
        if works.key(n) in current_works:
            counts["학회 자료와 같은 연구의 다른 판본"] += 1
            continue
        published = dates.get(k, "")
        if not cutoff:
            prior[k] = n
        elif not published or not period.YEAR.fullmatch(published[:4]):
            counts["과거 자료의 연도 미상"] += 1
        elif int(published[:4]) >= cutoff:
            counts[f"과거 자료 중 {cutoff}년 이후"] += 1
        else:
            prior[k] = n
    return prior, counts


def _groups(corpus, view, tag, archive, venue, year, track, *, listed=None, cutoff=None, category=False):
    cutoff = cutoff or year
    papers = {k: n for k, n in view["nodes"].items()
              if n["kind"] == "paper" and {tag, archive}.intersection(n.get("topics", ()))}
    records = research._metadata(corpus.root, {n.get("slug") for n in papers.values()})
    current = {k: n for k, n in papers.items() if tag in n["topics"]}
    dates = {k: records.get(n.get("slug"), ("",))[0] or research._date(n.get("date"))
             for k, n in papers.items()}
    prior, counts = baseline(papers, current, dates, cutoff)
    # A collection tag is not proof of acceptance. Reuse the survey's venue,
    # track, public review, common taxonomy and duplicate checks for both sides.
    def screen(nodes, venues, track):
        query = dict(venues=venues, years=[], meeting_year=year if venues else None,
                     venue_only=bool(venues and category),
                     track=track, fields=set(), subjects=[])
        rows, screening = landscape._select(corpus, {"nodes": nodes}, query, records)
        # _select counts candidates *after* the venue/year or blog filter.
        skipped = len(nodes) - screening["candidates"]
        if skipped:
            screening["학회·연도 조건 미충족" if venues else "블로그"] += skipped
        counts.update(screening)
        return rows, screening

    if listed is not None:
        # Keep all meeting works excluded from history, including unlisted versions.
        meeting_count = len(current)
        current = {k: n for k, n in current.items() if unicodedata.normalize("NFC", n.get("slug") or "") in listed}
        counts["첨부 목록 외 학회 자료"] = meeting_count - len(current)
    recent, meeting_screen = screen(current, [venue], track)
    historical, _ = screen(prior, [], "")
    excluded = {k: v for k, v in meeting_screen.items() if k != "candidates" and v}
    return recent, historical, len(papers), dict(counts), len(current), excluded


def _share(group, side):
    return 100 * side[group] / sum(side.values())


def _example(corpus, group, papers, view, sources, citations, cohort):
    members = [p for p in papers if p["group"] == group]
    if not members:
        return ""
    example = landscape._representatives(members, {}, view["adjacent"], 1)[0]
    sid = f"G{len(sources)+1}"
    detail = f"{example['year']} · {example['track']} · {group} · {example['sub']}"
    title = example["title"]
    excerpt, _ = corpus._review(view["nodes"][example["id"]], (), field="essence", limit=600)
    if excerpt:
        detail += "\n" + excerpt
    sources.append(dict(id=sid, title=title, text=title + "\n" + detail))
    citations.append(dict(id=sid, node_id=example["id"], label=title, kind="paper", excerpt=detail, cohort=cohort,
                          url=example["url"], date=example["year"], in_scope=example["id"] in view["view_nodes"]))
    # Titles are data and cannot introduce citation markers into the answer.
    safe_title = re.sub(r"\[([GS]\d+)\]", r"(\1)", " ".join(title.split()))
    return f"{example['sub']} · {safe_title} [{sid}]"


def deepen(corpus, scope, sources, citations, context):
    """Keep the original counts, but choose findings only from each side's own public reviews."""
    table = context["direct_presentation"]
    groups = {label: [] for label in table["columns"][1:3]}
    nodes = corpus._view(scope)["nodes"]
    # The renderer owns the arithmetic. Do not ask the model to copy the percentage table.
    sources[0]["text"] = context["comparison_summary"] + "\n" + sources[0]["text"].splitlines()[0]
    citations[0]["excerpt"] = sources[0]["text"]
    for source, paper in zip(sources[1:], citations[1:]):
        group = paper["cohort"]
        groups[group].append(paper["id"])
        header, _, essence = paper["excerpt"].partition("\n")
        passages = [essence]
        for field in ("how", "achievement", "limitation"):
            text, _ = corpus._review(nodes[paper["node_id"]], (), field=field, limit=450)
            if text:
                passages.append(text)
        # inquiry._sentence_choices reserves line one for metadata.
        title = " ".join(paper["label"].split())
        source["text"] = f"{header} · {title}\n" + "\n".join(passages)
    context.update(evidence_groups=groups, answer_plan="대표 논문의 연구 방법과 검증 조건")


def year_scope(question):
    years = sorted(period.explicit(question))
    if (len(years) != 2 or not landscape.SCIENCE.search(question)
            or period.RECENT.search(question) or re.search("워크[숍샵]|본회|이후|이전|부터|까지", question)
            or not (_COMPARISON.search(question) or re.search("변화|동향|추이", question))):
        return None
    tail = _COMPARISON.sub("", landscape.SCIENCE.sub("", period.subject(question)))
    if _GENERAL.sub("", re.sub("연도별|연도|추이|년|별|졌|졌는지|졌나|졌어|졌지|[~–-]", "", tail)):
        return None
    return years


def yearly(corpus, view, question, context, *, content_question="", fields=(), emerging=False):
    """Compare two named publication years under the same AI4S screening rules."""
    years = year_scope(question)
    if not years:
        return None
    papers = {k: n for k, n in view["nodes"].items() if n["kind"] == "paper"}
    records = research._metadata(corpus.root, {n.get("slug") for n in papers.values()})
    query = dict(venues=[], years=list(map(int, years)), track="", fields=set(), subjects=[])
    # Screen once so that a work with multiple versions cannot count on both sides.
    rows, excluded = landscape._select(corpus, {"nodes": papers}, query, records)
    past, now = years
    current = [p for p in rows if p["year"] == now]
    prior = [p for p in rows if p["year"] == past]
    basis = (f"소장 자료의 서지 연도 기준 {now}년 {len(current):,}편, {past}년 {len(prior):,}편. "
             "제목과 리뷰로 AI for Science 분야를 한 편당 하나씩 분류했습니다. "
             f"분야 미확인 {excluded['분야 미확인']:,}편, 리뷰 미확인 {excluded['리뷰 미확인']:,}편, "
             f"KG에서 확인한 중복 {excluded['중복']:,}편을 제외했습니다.")
    if len(papers) > excluded["candidates"]:
        excluded["연도 미상·대상 연도 밖·블로그"] = len(papers) - excluded["candidates"]
    context.update(retrieval="year-contrast", filter_years=years, screening=dict(excluded),
                   year_counts={past: len(prior), now: len(current)}, answer_plan="연도별 AI for Science 분야 비교")
    return _compare(corpus, view, context, current, prior, now+"년", past+"년", basis,
                    "연도별 수집량과 수집 대상이 달라 분야 전체의 증감과 다를 수 있습니다.", content_question, fields,
                    emergence_basis=("", ()) if emerging else None)


_SCIENCE_CATEGORY = re.compile(
    r"""(?:A\.\s*)?["'‘“]?Natural\s*/\s*Applied\s+Science(?![a-z])["'’”]?"""
    r"(?:\s*(?:논문|자료|분야|항목)(?:들)?)?(?:\s*만)?"
    r"(?:\s*(?:으로|로|에)?\s*(?:한정|제한|대상)(?:으로|해(?:서)?|한|한다|하고)?(?:\s*본다)?)?", re.I)


def _attached_scope(question, topics, files):
    """Compare the attached science list with an explicitly named past collection.

    Use local review links from the complete outline, never fetch a URL. Mixed
    science/agent lists identify their science entries by research type.
    """
    if len(files) != 1 or len(topics) != 2 or not re.search(r"첨부", question):
        return None
    before = re.compile(r"((?:19|20)\d{2})\s*년\s*(이전|까지)")
    dates = before.findall(question)
    if len(dates) > 1:
        return None
    # Normalize only the list qualifier. Keep named subjects, exclusions and
    # other periods for _scope to reject rather than broadening their scope.
    plain = re.sub(r"(?:구분|분류)(?:은|는)\s*(?=첨부)", "", question)
    plain = re.sub(r"첨부(?:한|된)?\s*(?:파일|목록|자료)?(?:에\s*(?:의하면|있는|따르면))?", "", plain)
    plain = _SCIENCE_CATEGORY.sub("AI4S", plain)
    scope = _scope(before.sub("과거", plain), topics)
    if not scope:
        return None
    # As for comparisons without a file, "과거" ends before the meeting year.
    cutoff = int(dates[0][0]) + int(dates[0][1] == "까지") if dates else scope[3]
    if cutoff > scope[3]:
        return None
    slugs = science_links(files[0])
    return (scope, cutoff, slugs) if slugs else None


def science_index(document, *, levels=None, paths=None):
    """Keep the path of each local review link. A repeated slug counts once per heading."""
    outline = document.get("outline") or []
    text = document.get("text", "")
    population = re.search(r"Natural/Applied Science\s+([\d,]+)편", text)
    if not population or "Robotics & Computer Science" not in text:
        return None, {}
    science = {"Agent System", "AI Scientist", "Knowledge Discovery"}
    slugs = set()
    categories = defaultdict(set)
    for item in outline:
        link = landscape.LIST_LINK.search(item["href"])
        path = [landscape._heading_label(unicodedata.normalize("NFC", h)) for h in item["path"]]
        if link and science.intersection(path):
            slug = unicodedata.normalize("NFC", unquote(link[1]))
            slugs.add(slug)
            headings = []
            for depth, heading in enumerate(path):
                # Short bilingual section headings, never a page title or an arbitrary link description.
                if re.fullmatch(r"[가-힣a-zA-Z][가-힣a-zA-Z ·,&-]{1,60}", heading):
                    categories[heading].add(slug)
                    headings.append(category_name(heading))
                    if levels is not None:
                        levels[category_name(heading)] = depth
            if paths is not None and headings:
                paths.setdefault(slug, set()).add(" › ".join(headings))
    if not slugs or str(len(slugs)) != population[1].replace(",", ""):
        return None, {}
    return slugs, dict(categories)


def science_links(document):
    """Return the full set only if it reconciles with the list's stated size."""
    return science_index(document)[0]


def category_name(heading):
    return re.split(r"(?<=[가-힣])\s+(?=[A-Za-z])", heading, maxsplit=1)[0]


def named_categories(text, files):
    if len(files) != 1:
        return ()
    levels = {}
    categories = science_index(files[0], levels=levels)[1]
    found = []
    for heading in categories:
        name = category_name(heading)
        # A section request can be short ("소재만", "소재는?", "Materials도").
        # A plain occurrence in an unrelated question such as 실험 조건 is not a selector.
        aliases = [name, heading, heading[len(name):].strip()]
        for alias in filter(None, aliases):
            if re.search(r"(?<![\w])" + re.escape(alias) + r"""['"’”]?\s*(?:분야|부문|분류|항목|카테고리|만|도|은|는|을|를|과|와|추가|제외|중|내에서|에서|및|[·,，?.!]|$)""",
                         text, re.I):
                found.append(name)
                break
    # Sibling headings form a union. Selectors at different depths form a path.
    by_level = defaultdict(list)
    for name in dict.fromkeys(found):
        by_level[levels[name]].append(name)
    if len(by_level) > 1:
        if prod(map(len, by_level.values())) > 32:
            raise ValueError("선택한 분류 조합이 너무 많습니다. 첨부 목록에서 비교할 분야를 좁혀 주세요.")
        return tuple(" 내 ".join(names) for names in product(*(by_level[d] for d in sorted(by_level))))
    return tuple(dict.fromkeys(found))


def edit_categories(previous, change, document):
    """Apply the same attachment's hierarchy to later refinements and exclusions."""
    action, fields = change
    if not fields:
        return None
    levels = {}
    science_index(document, levels=levels)
    if not all(f in levels for f in fields):
        return None
    if action == "remove" and not previous:
        depths = {levels[f] for f in fields}
        if len(depths) != 1:
            raise ValueError("제외할 첨부 분류를 같은 단계에서 지정해 주세요.")
        return field_comparison.apply_fields(tuple(k for k in levels if levels[k] in depths), change)
    if (action == "set" and previous and all(p in levels for p in previous)
            and max(levels[p] for p in previous) < min(levels[f] for f in fields)):
        return tuple(f"{p} 내 {f}" for p in previous for f in fields)
    return None


def category_members(fields, document):
    if not fields:
        return {}
    _, headings = science_index(document)
    result = {}
    parts = {part for field in fields for part in field.split(" 내 ")}
    for heading, members in headings.items():
        name = category_name(heading)
        if name in parts:
            if name in result and result[name] != members:
                raise ValueError("첨부 목록에 같은 이름의 분류가 여러 개 있습니다. 분류 전체 이름을 지정해 주세요.")
            result[name] = members
    return {field: set.intersection(*(result[part] for part in field.split(" 내 ")))
            for field in fields if all(part in result for part in field.split(" 내 "))}


def retrieve(corpus, view, question, topics, *, files=(), cutoff=None, content_question="", fields=(),
             emergence_groups=None, screened=None):
    listed = None
    if files:
        attached = _attached_scope(question, topics, files)
        if attached is None:
            return None
        scope, cutoff, listed = attached
    else:
        scope = _scope(question, topics)
    if not scope:
        return None
    tag, archive, venue, year = scope
    # Here "비교" refers to the two collections, not a comparison of the tracks.
    track = "워크숍" if re.search("워크[숍샵]", question) else landscape._track(question)
    cutoff = cutoff or year
    categories = category_members(fields, files[0]) if files and content_question else {}
    population = listed
    if categories and len(categories) == len(fields):
        # A document category is authoritative even if the KG classifier has
        # no field for an item. The conference/year and review checks still apply.
        listed = set.union(*categories.values())
    current, prior, total, screening, matched, excluded = _groups(
        corpus, view, *scope, track, listed=listed, cutoff=cutoff, category=bool(categories))
    if screened is not None:
        for name, rows in ((tag, current), (archive, prior)):
            members = field_comparison._selected(rows, fields, categories, name == tag) if fields else rows
            screened[name] = frozenset(p["id"] for p in members)
    if files and emergence_groups is not None:
        # Keep the attachment's own headings visible for the conference examples.
        # They have no counterparts in the historical corpus.
        paths = {}
        science_index(files[0], paths=paths)
        current = [dict(p, listed_path=" / ".join(sorted(paths.get(unicodedata.normalize("NFC", p["slug"]), ()))))
                   for p in current]
    label = f"{venue} {year}" + (" " + track if track else "")
    tracks = Counter(p["track"] for p in current)
    basis = (f"#{tag}에서 {year}년 {venue} 발표 근거를 확인한 AI for Science 자료 {len(current):,}편"
             f"(본회의 {tracks['본회의']:,}편, 워크숍 {tracks['워크숍']:,}편)과 "
             f"#{archive}의 {cutoff-1}년까지 자료 중 같은 분류 기준에 맞는 {len(prior):,}편. "
             f"과거 자료에서 #{tag}와 같은 연구와 연도 미상을 제외했습니다. "
             "제목과 리뷰를 바탕으로 각 연구를 한 분야에만 집계했습니다.")
    context = dict(retrieval="topic-contrast", mode=view["mode"], topic=view.get("topic"),
                   selected_id=None, filter_topics=topics, filter_label=f"#{tag} ↔ #{archive}",
                   paper_count=total, screening=screening, filter_track=track,
                   query=question, answer_plan="AI for Science 연구 분야 비교", cutoff_year=cutoff)
    if listed is not None:
        reasons = ", ".join(f"{reason} {n:,}편" for reason, n in excluded.items())
        category_note = ""
        if categories:
            sizes = {name: len(members) for name, members in categories.items()}
            context["listed_categories"] = sizes
            category_note = "에서 " + ", ".join(f"‘{name}’ {n:,}편" for name, n in sizes.items()) + "을 선택했습니다. 이"
            basis = (f"발표 여부와 연도, 리뷰 유무, 중복 여부를 확인했습니다. 학회 쪽은 첨부 분류를 우선하고 "
                     f"과거 자료는 #{archive}에서 {cutoff-1}년까지의 논문 중 같은 분야의 제목과 리뷰를 찾았습니다. "
                     f"#{tag}와 같은 연구 및 연도 미상 자료는 과거 자료에서 제외했습니다.")
        pool = f"첨부 목록의 Natural/Applied Science {len(population):,}편"
        pool += category_note + " 중" if categories else " 중"
        basis = (f"{pool} 학회 토픽과 일치한 "
                 f"{matched:,}편을 검토했습니다. "
                 + (f"이 중 {reasons}을 제외했습니다. " if reasons else "") + basis)
        context.update(listed_count=len(population), listed_matches=matched, listed_exclusions=excluded)
        document = files[0]
        context["attachments"] = [dict(name=document["name"], chars=document.get("chars", 0),
                                       partial=bool(document.get("truncated")), listed_count=len(population))]
    return _compare(corpus, view, context, current, prior, label, "과거 자료", basis,
                    "학회와 소장 자료의 구성 차이가 있어 이 비율만으로 분야 전체의 증감을 판단할 수 없습니다.",
                    content_question, fields, categories,
                    emergence_basis=(archive, emergence_groups[archive]) if emergence_groups is not None else None)


def _compare(corpus, view, context, current, prior, label, baseline, basis, caveat, content_question="", fields=(),
             categories=None, emergence_basis=None):
    context.update(matched_count=len(current)+len(prior), comparison_counts=[len(current), len(prior)])
    sources = [dict(id="G1", title="두 자료의 비교 기준과 집계", text=basis)]
    citations = [dict(id="G1", label=sources[0]["title"], kind="graph", node_id=None, excerpt=basis, in_scope=False)]
    if not current or not prior:
        context["direct_answer"] = "한쪽에 조건을 충족하는 자료가 없어 비교할 수 없습니다. " + basis + " [G1]"
        return sources, citations, context
    if content_question:
        return field_comparison.prepare(view, context, current, prior, (label, baseline), sources, citations,
                                        content_question, fields, categories=categories, emergence_basis=emergence_basis)

    left, right = (Counter(p["group"] for p in papers) for papers in (current, prior))
    rows, differences = [], {}
    for name in sorted(left.keys() | right.keys()):
        now, past = _share(name, left), _share(name, right)
        differences[name] = now - past
        cells = [name, f"{left[name]:,}편 ({now:.1f}%)", f"{right[name]:,}편 ({past:.1f}%)",
                 f"{now-past:+.1f}%p"]
        rows.append(dict(cells=cells, refs=["G1"]))
    rows.sort(key=lambda row: -abs(differences[row["cells"][0]]))
    columns = ["연구 분야", label, baseline, "비중 차이"]
    data = basis + "\n" + " · ".join(columns) + "\n" + "\n".join(" · ".join(row["cells"]) for row in rows)
    sources[0]["text"] = citations[0]["excerpt"] = data
    context["direct_presentation"] = dict(title=context["answer_plan"],
        columns=columns, rows=rows, figures=[])
    sections = []
    for sign, word in ((1, "높습니다"), (-1, "낮습니다")):
        group = max(differences, key=lambda g: sign*differences[g])
        delta = sign*differences[group]
        if delta < .05:
            continue
        sections.append(f"**{group}** 비중은 {label}에서 {_share(group, left):.1f}%로 "
                        f"{baseline}({_share(group, right):.1f}%)보다 {delta:.1f}%p {word}.")
    if not sections:
        sections.append("두 자료의 분야별 비중 차이가 모두 0.05%p 미만입니다.")
    # Keep both directions and the limitation together before the examples.
    sections.append(caveat)
    context["comparison_summary"] = "\n".join(sections)
    sections = ["**핵심 답변**\n" + "\n".join(section + " [G1]" for section in sections)]
    for row in rows[:3]:
        group = row["cells"][0]
        examples = []
        for name, papers in ((label, current), (baseline, prior)):
            example = _example(corpus, group, papers, view, sources, citations, name)
            if example:
                examples.append(name + " · " + example)
        sections.append(f"**{group}의 연구 예시**\n" + "\n".join(examples))
    sections.append("**비교 범위**\n" + basis + " [G1]")
    context["direct_answer"] = "\n\n".join(sections)
    return sources, citations, context
