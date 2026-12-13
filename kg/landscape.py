"""Population retrieval for science surveys. No network, writes, or query-supplied paths."""
from __future__ import annotations

from collections import Counter, defaultdict
from functools import lru_cache
import json
import math
from pathlib import Path
import re

if __package__:
    from . import research, answer_text
else:
    import research
    import answer_text


VENUES = {
    "NeurIPS": r"neur[- ]?ips|nips|(?:advances in |conference on )?neural information processing systems",
    "ICML": r"icml|international conference on machine learning",
    "ICLR": r"iclr|international conference on learning representations",
    "AAAI": r"aaai|association for the advancement of artificial intelligence",
    "CVPR": r"cvpr|conference on computer vision and pattern recognition",
    "KDD": r"kdd|knowledge discovery and data mining",
    "ACL": r"acl|association for computational linguistics",
}
SCIENCE = re.compile(r"ai[\s-]*(?:4|for)[\s-]*s(?:cience)?(?![a-z])|과학\s*(?:연구용\s*)?(?:인공지능|AI)|인공지능\s*기반\s*과학", re.I)
SURVEY = re.compile(r"흐름|동향|현황|주제별|분야별|분류|정리|종합|개관|묶어|묶고|landscape|overview|survey|trends?|group by", re.I)
# Positive tasks, not method labels like transformer or diffusion. Secondary matches
# preserve bridges across fields without counting a paper twice in the totals.
DOMAINS = {
    "재료와 화학 설계": {
        "결정 구조 설계": r"crystals?|crystalline|결정\s*구조|결정질",
        "원자 간 상호작용": r"interatomic|atomistic|atomic potential|force fields?|원자\s*간|분자\s*동역학",
        "화학 반응과 합성": r"chemistr\w*|chemical|cataly(?:tic|sis|sts?)|retrosynth\w*|reaction pathways?|화학(?!습)|촉매|역합성",
        "신소재와 에너지": r"materials? (?:science|design|discovery|property|generation)|batter(?:y|ies)|electrolyte\w*|alloys?|semiconductors?|배터리|신소재|재료\s*(?:탐색|설계|발견)|전해질",
    },
    "분자와 생명과학": {
        "단백질과 구조": r"proteins?|peptides?|enzymes?|antibod\w*|단백질|효소|항체",
        "분자 설계와 신약": r"molecul\w+|drug (?:discovery|design|response|target|repurpos\w*)|ligands?|분자\s*(?:구조|설계|생성|특성|표현)|신약\s*(?:개발|후보|발견|탐색)",
        "세포와 유전체": r"genom\w*|gene (?:expression|regulation|perturbation)|transcriptom\w*|rna|dna|single[- ]cell|biological (?:sequences?|function|data|systems?)|cellular (?:response|dynamics)|세포|유전체|유전자",
    },
    "기상과 지구과학": {
        "날씨 예측": r"weather|meteorolog\w*|precipitation|cyclones?|typhoons?|기상|날씨|일기\s*예보|강수|태풍",
        "기후와 대기": r"climate|atmospher\w+|air quality|carbon emissions?|기후|대기\s*(?:질|오염|역학)",
        "지구 관측과 수문": r"hydrolog\w*|seismic|earthquake\w*|ocean\w*|earth (?:observation|system\w*|dynamics)|remote sensing|flood\w*|수문학|지진|해양|원격\s*탐사",
    },
    "물리계와 수치 해석": {
        "유체와 연속체": r"fluid\w*|turbulen\w+|aerodynamic\w*|navier.stokes|유체|난류",
        "미분방정식과 연산자": r"pdes?|partial differential|neural operators?|physics[- ]informed (?:neural networks?|solvers?)|편미분|신경\s*연산자",
        "양자와 입자": r"quantum|particle physics|lattice field|양자|입자\s*물리",
        "물리 시뮬레이션과 관측": r"physics (?:simulation|modeling|simulator|phenomena|experiments?|time series|formula)|physical (?:simulation|systems?|laws)|multi[- ]physics|computational physics|astrophysic\w*|astronom\w*|cosmolog\w*|galax\w+|물리\s*(?:시뮬레이션|법칙|현상)|천문|우주론",
    },
    "과학 연구 자동화": {
        "가설 생성과 검증": r"scientific hypothes\w+|hypothesis (?:generation|discovery)|가설\s*(?:생성|발굴)",
        "실험 설계와 자동화": r"self.driving lab\w*|autonomous lab\w*|experimental design|laboratory automation|자율\s*실험|실험\s*(?:자동화|설계\s*최적화)",
        "연구 에이전트와 평가": r"ai (?:co[ -]?)?scientists?|scientific (?:discovery|research|reasoning|agents?|workflows?)|ai research agents?|automated research|과학적?\s*(?:발견|추론|연구\s*자동화)|과학\s*연구\s*에이전트",
    },
    "의료와 뇌과학": {
        "뇌와 신경 신호": r"neuroscien\w*|fmri|eeg|(?<!embodied )brain(?![- ]inspired)|neural (?:recording|activity|signals?)|뇌파|뇌\s*(?:활동|영상)|신경\s*신호",
        "의료 영상": r"radiolog\w*|medical imag\w+|mri|pathology|histopatholog\w*|의료\s*영상|병리학",
        "임상 추론과 예측": r"clinical|diagnosi\w*|healthcare|medical|electronic health|cancer|disease\w*|환자|임상|의학|질병",
    },
    "수학적 발견과 증명": {
        "정리 증명": r"theorem prov\w*|formal proof\w*|mathematical proofs?|정리\s*증명|형식\s*증명",
        "수학적 발견": r"mathematical discovery|mathematical conjectures?|symbolic regression|수학적\s*발견|기호\s*회귀",
    },
}
PATTERNS = [(domain, sub, re.compile(r"(?<![a-z])(?:"+expr+r")(?![a-z])", re.I))
            for domain, subs in DOMAINS.items() for sub, expr in subs.items()]


def _alias(pattern):
    return re.compile(r"(?<![a-z])(?:"+pattern+r")(?![a-z])", re.I)


def intent(question):
    if not SURVEY.search(question):
        return None
    venues = [name for name, pattern in VENUES.items() if _alias(pattern).search(question)]
    science = bool(SCIENCE.search(question))
    subjects = [p for p in PATTERNS if p[0] not in question and (p[2].search(question) or p[1] in question)]
    fields = {name for name in DOMAINS if name in question} | {p[0] for p in subjects}
    if not venues and not science and not fields:
        return None
    years = sorted({int(y) for y in re.findall(r"(?:19|20)\d\d", question)})
    if len(years) == 2 and re.search(r"\d{4}년?\s*(?:[-~–—]|부터|to)\s*\d{4}", question):
        years = list(range(years[0], years[1]+1))
    track = ""
    if re.search(r"본회(?:의)?|본\s*학회|메인\s*트랙|워크[숍샵]\s*제외|main (?:track|conference)", question, re.I) and not re.search(r"워크[숍샵].{0,6}(?:포함|함께|비교)|(?:및|와)\s*워크[숍샵]",question):
        track = "본회의"
    elif re.search(r"워크[숍샵]|workshop", question, re.I) and not re.search(r"본회|포함|비교|main track", question, re.I):
        track = "워크숍"
    return dict(venues=venues, science=science, fields=fields, subjects=subjects, years=years, track=track)


@lru_cache(maxsize=8000)
def _read_header(path, stamp):
    with path.open(encoding="utf-8", errors="replace") as stream:
        raw = stream.read(6500)
    raw = re.split(r"(?im)^#{0,3}\s*(?:references|bibliography)\s*$", raw)[0]
    # Keep matching windows short so a reference in the introduction cannot act as the venue.
    raw = re.sub(r"(?<=[a-z])-\n(?=[a-z])", "", raw)
    return "\n".join(x.strip() for x in raw.splitlines() if x.strip())


def _header(corpus, node):
    path, _ = corpus._review_path(node)
    if not path:
        return ""
    path = path.with_name("text.md")
    try:
        if path.is_symlink():
            return ""
        return _read_header(path, path.stat().st_mtime_ns)
    except OSError:
        return ""


_NEGATIVE = re.compile(r"under review|submitted (?:to|for)|submission (?:to|and formatting)|do not distribute|withdrawn|rejected|심사\s*중|투고\s*중", re.I)
_CONFIRMED = re.compile(r"(?:^|\s)(?:\d+\s*(?:st|nd|rd|th) conference on|published (?:as|at|in)|accepted (?:as|at|by|to|for|in)|presented (?:at|in)|proceedings of|paper at|appeared in)", re.I)


def _venue(node, venue, year, header, name):
    """A collection tag, an OpenReview URL or a conferencePaper type is only a lead."""
    alias = _alias(VENUES[name])
    tags = " ".join(node.get("topics", [])).lower()
    tagged = name.lower() in tags or (name == "NeurIPS" and re.search(r"\bnips\d", tags))
    if alias.search(venue) and _NEGATIVE.search(venue):
        return "투고·심사", year
    metadata = bool(alias.search(venue))
    lines = header.splitlines()
    matched = []
    for i, line in enumerate(lines):
        if not alias.search(line) and not re.search(r"conference on|international confer|workshop|under review", line, re.I):
            continue
        window = " ".join(lines[i:i+3])[:330]
        if not alias.search(window):
            continue
        if _NEGATIVE.search(window) or (i and _NEGATIVE.search(lines[i-1][-110:])):
            return "투고·심사", year
        if _CONFIRMED.search(window) or (re.search("workshop", window, re.I) and
                                        re.search(r"\b(?:19|20)\d\d\b", window) and
                                        re.match(r"(?i)^(?:the |\d|icml|neurips|iclr)", window)):
            matched.append(window)
    if matched or metadata:
        evidence = matched[0] if matched else venue
        years = re.findall(r"\b(?:19|20)\d\d\b", evidence)
        yr = years[0] if years else year
        track = "워크숍" if re.search(r"workshop", evidence + (" "+venue if metadata else ""), re.I) else "본회의"
        return track, yr
    return ("발표 미확인" if tagged else ""), year


def _sections(raw):
    # Read review content only. No front matter, related-paper blurbs, figures, or private notes.
    sections = {}
    for heading, body in re.findall(r"(?ims)^##\s+([^\n]+)\n(.*?)(?=^#{1,3} |\Z)", raw):
        key = heading.split(" & ")[0].strip().lower()
        if key not in {"essence", "how", "achievement", "limitation", "방법", "성과", "요약", "한계"}:
            continue
        lines = []
        for line in body.splitlines():
            if not line.strip() or line.lstrip().startswith(("!", "*Fig", "|", "<", "![", "http")):
                continue
            line = re.sub(r"^(?:\d+\.\s*|[-*]\s+)", "", line.strip()).replace("**", "")
            if line and not re.search(r"\[[GS]\d+\]|(?:\.{3}|…)$", line):
                lines.append(line)
        sections[key] = " ".join(lines)
    return tuple(sections.get(k) or sections.get(ko,"") for k,ko in (
        ("essence","요약"), ("achievement","성과"), ("how","방법"), ("limitation","한계")))


@lru_cache(maxsize=4200)
def _review(path, stamp):
    with path.open(encoding="utf-8") as stream:
        return _sections(stream.read(64000))


def _record(corpus, node):
    path, url = corpus._review_path(node)
    if path:
        try:
            summary, result, method, limit = _review(path, path.stat().st_mtime_ns)
            if result or summary:
                return (summary, result, method, limit), url
        except (OSError, UnicodeError):
            pass
    return None, None


def _classify(title, content):
    summary, result, method, _ = content
    if re.search(r"humanoid|home assistants?|robot (?:learning|navigation|manipulation)|robotic control",title,re.I):
        return None
    score = Counter()
    topics = {}
    for domain, sub, pattern in PATTERNS:
        points = (6 * bool(pattern.search(title)) + 3 * bool(pattern.search(summary))
                  + 1 * bool(pattern.search(result[:400])) + 1 * bool(pattern.search(method[:300])))
        if points >= 3 or (not summary and points):
            score[domain] += points
            if domain not in topics or topics[domain][0] < points:
                topics[domain] = (points, sub)
    if not score:
        return None
    best = max(score, key=score.get)
    return best, topics[best][1], [k for k in score if k != best and score[k]>=6]

def _short(value, limit):
    parts = []
    for sentence in answer_text.sentences(value):
        if len(" ".join(parts + [sentence])) > limit:
            break
        parts.append(sentence)
    return " ".join(parts)


@lru_cache(maxsize=1)
def _offline(folder, stamp, binary_stamp):
    # Reuse only local Qwen Essence vectors. Never send a paper to an embedding service.
    data = json.loads((folder / "_search_index.offline.json").read_text(encoding="utf-8"))
    if not data["model"].lower().startswith("qwen") or data["quant"]!="int8-l2norm" or data["dim"]!=768:
        return {}
    result = {}
    with (folder / "_search_index_offline_emb.bin").open("rb") as stream:
        if stream.seek(0, 2) != 768 * len(data["chunks"]):
            return {}
        for i, chunk in enumerate(data["chunks"]):
            if chunk["section"]!="Essence":
                continue
            stream.seek(i*768)
            result[chunk["slug"]] = (chunk["text"], stream.read(768))
    return result


def _vectors(corpus, papers):
    folder = corpus.papers_root.parent / "_cross"
    try:
        files = [folder / name for name in ("_search_index.offline.json","_search_index_offline_emb.bin")]
        if folder.is_symlink() or any(p.is_symlink() for p in files):
            return {}
        index = _offline(folder, *(p.stat().st_mtime_ns for p in files))
    except (OSError, KeyError, ValueError, TypeError, AttributeError):
        return {}
    vectors = {}
    for p in papers:
        text, vector = index.get(p["slug"], ("", None))
        summary = p["content"][0]
        if vector and summary and summary[:100] in text.replace("**",""):
            vectors[p["id"]] = memoryview(vector).cast("b")
    return vectors


def _terms(paper):
    return set(re.findall(r"[a-z]{4,}|[가-힣]{3,}", (paper["title"]+" "+paper["content"][0]).casefold())) - {
        "with", "from", "using", "model", "learning", "models", "based", "제안한다", "제안하는", "기반으로"}


def _representatives(members, vectors, adjacent, limit):
    """Subtopic coverage first. Within a subtopic rank by proximity to its centroid and KG neighbours."""
    subgroups = defaultdict(list)
    for p in members:
        subgroups[p["sub"]].append(p)
    ranked = []
    for name, rows in sorted(subgroups.items(),key=lambda x:(-len(x[1]),x[0])):
        ids = {p["id"] for p in rows}
        vecs = [vectors[k] for k in sorted(ids) if k in vectors]
        center = list(map(sum, zip(*vecs))) if vecs else []
        norm = math.sqrt(sum(a*a for a in center)) or 1
        freq = Counter(t for p in rows for t in _terms(p))

        def score(p):
            key = p["id"]
            links = sum(e["relation"]=="related_paper" and e["target"] in ids and e["source"] in ids
                        for e in adjacent.get(key, ()))
            vec = vectors.get(key)
            if vec is not None and center:
                similarity = sum(x*y for x,y in zip(vec,center))/(norm * (math.sqrt(sum(x*x for x in vec)) or 1))
            else:
                terms = _terms(p)
                similarity = sum(freq[t] for t in terms) / (len(rows)*max(1,len(terms)))
            quality = sum(bool(x) for x in p["content"])/4
            return (-similarity - min(links,6)*.035 - .35*quality, p["title"])
        ranked.append(sorted(rows, key=score))
    chosen = []
    covered = set()
    while ranked and len(chosen)<limit:
        for rows in ranked:
            if not rows or len(chosen)>=limit:
                continue
            # Use different years/tracks on later passes when there is a choice.
            pick = next((p for p in rows if (p["year"],p["track"]) not in covered), rows[0])
            chosen.append(pick)
            covered.add((pick["year"],pick["track"]))
            rows.remove(pick)
        ranked = [r for r in ranked if r]
    return chosen


def _select(corpus, view, query, records):
    counts = Counter()
    eligible = []
    venues = query["venues"]
    for key,node in view["nodes"].items():
        if node["kind"]!="paper" or ("affiliated" in query and key not in query["affiliated"]):
            continue
        slug = node.get("slug","")
        date, venue, kind = records.get(slug, ("","",""))
        year = (date or node.get("date",""))[:4]
        if venues:
            header = _header(corpus,node)
            candidates = []
            for name in venues:
                publication = venue if kind!="preprint" or re.search(r"proceedings|conference|workshop",venue,re.I) else ""
                track, yr = _venue(node, publication, year, header, name)
                if track:
                    candidates.append((name,track,yr))
            if not candidates:
                if not any(_alias(VENUES[v]).search(venue) for v in venues):
                    continue
                candidates.append((venues[0],"발표 미확인", year))
            name, track, year = min(candidates, key=lambda x:x[1] not in ("워크숍","본회의"))
        elif query.get("journal"):
            if venue.casefold()!=query["journal"].casefold():
                continue
            name, track = venue, "학술지" if kind not in ("preprint","blogPost") else "발표 미확인"
        else:
            name, track = venue or "소장 자료", "프리프린트" if kind=="preprint" else "소장 자료"
            if kind=="blogPost":
                continue
        if query["years"] and (not year.isdigit() or int(year) not in query["years"]):
            continue
        counts["candidates"] += 1
        if track in ("투고·심사","발표 미확인"):
            counts[track]+=1
            continue
        if query["track"] and track!=query["track"]:
            counts["다른 트랙"]+=1
            continue
        content, url = _record(corpus,node)
        if not content:
            counts["리뷰 미확인"]+=1
            continue
        title = node["label"]
        match = _classify(title, content)
        if (not match or query["fields"] and not query["fields"].intersection([match[0],*match[2]])
                or query["subjects"] and not any(pat.search(title+" "+content[0]) for _,_,pat in query["subjects"])):
            counts["분야 미확인"]+=1
            continue
        group, sub, secondary = match
        eligible.append(dict(id=key, slug=slug, title=title, year=year, venue=name, track=track,
                             group=group, sub=sub, secondary=secondary, content=content, url=url,
                             doi=re.sub(r"^https?://(?:dx\.)?doi.org/","",node.get("doi","").casefold())))
    rows, dois, titles = [],set(),set()
    for p in sorted(eligible,key=lambda p:(p["track"]=="워크숍", -sum(map(bool,p["content"])),p["id"])):
        title = re.sub(r"\W+","", p["title"].casefold())
        if title in titles or p["doi"] and p["doi"] in dois:
            counts["중복"]+=1
            continue
        titles.add(title)
        if p["doi"]:
            dois.add(p["doi"])
        rows.append(p)
    return rows,counts


def retrieve(corpus, view, question, context):
    query = intent(question)
    if not query:
        return None
    records = research._metadata(corpus.root,{n.get("slug") for n in view["nodes"].values() if n["kind"]=="paper"})
    if not query["venues"]:
        journals = sorted({v for _,v,_ in records.values() if v and len(v)>3 and v.casefold() not in
                           ("preprint","arxiv","arxiv.org")}, key=len, reverse=True)
        subject = SCIENCE.sub(" ", question)
        query["journal"] = next((v for v in journals if _alias(re.escape(v)).search(subject)), "")
        if not query["journal"] and not query["science"]:
            return None
    if not query["science"] and not query["fields"]:
        return None
    label = " · ".join(query["venues"]) or query.get("journal") or ""
    label = " · ".join(filter(None, (context.get("filter_label"),label))) or "전체 KG"
    org = research._intent(view, question, None)
    if org:
        query["affiliated"], _ = research._publications(view, org[1])
        label += " · " + org[0]
    if query["years"]:
        label+=" "+"·".join(map(str,query["years"])) if len(query["years"])<4 else f" {min(query['years'])}–{max(query['years'])}"
    if query["track"]:
        label+=" "+query["track"]
    papers, counts = _select(corpus,view,query,records)
    groups=defaultdict(list)
    for p in papers:
        groups[p["group"]].append(p)
    vectors = _vectors(corpus,papers) if papers else {}
    concise = bool(re.search(r"간단|간략|한\s*줄|짧게|요점만|핵심만|brief|short",question,re.I))
    sources=[dict(id="G1",title=label+" 선별과 분류",text="")]
    citations=[dict(id="G1",kind="graph",node_id=None,label=sources[0]["title"],in_scope=True)]
    summaries=[]
    for group,members in sorted(groups.items(), key=lambda i:(-len(i[1]),i[0])):
        chosen=_representatives(members,vectors,view["adjacent"],1 if concise else 5)
        refs=[]
        for p in chosen:
            sid="G"+str(len(sources)+1)
            summary, result, method, limit = p["content"]
            parts = [_short(line,size) for line,size in ((summary,420),(result,540),(method,260),(limit,310))]
            excerpt = "\n".join(v for v in parts if v) or (summary or result)
            if len(excerpt)>5000:
                continue
            refs.append(sid)
            sources.append(dict(id=sid, title=p["title"], text=excerpt, group=group, sub=p["sub"],
                                track=p["track"], year=p["year"], venue=p["venue"]))
            publication=" · ".join(dict.fromkeys([p["venue"],p["track"]]))
            reference=" · ".join(filter(None,[p["year"],publication,p["title"]]))
            citations.append(dict(id=sid, kind="paper", node_id=p["id"], label=reference, url=p["url"],
                                  date=p["year"], publication=publication, in_scope=p["id"] in view["view_nodes"]))
        summaries.append(dict(name=group,count=len(members),subtopics=dict(Counter(p["sub"] for p in members).most_common()),
                              refs=refs,tracks=dict(Counter(p["track"] for p in members))))
    tracks = Counter(p["track"] for p in papers)
    coverage = " · ".join(f"{k} {v:,}편" for k,v in tracks.items())
    exclusions = ", ".join(f"{k} {v:,}편" for k,v in counts.items() if k!="candidates" and v)
    scope = (f"소장 자료 중 {label} 후보 {counts['candidates']:,}편을 검토함. "
             + (f"{exclusions} 제외. " if exclusions else "")
             + (f"제목과 리뷰에서 과학 과제가 식별된 {len(papers):,}편({coverage})을 {len(groups)}개 흐름으로 자동 분류함. "
                f"그중 {len(sources)-1}편의 리뷰를 본문 근거로 선정함. " if papers else
                "요청한 조건과 과학 과제를 확인할 수 있는 논문이 없음. ")
             + ("학회 표기와 채택 정보를 기준으로 하며 현장 발표 여부는 미확인. " if query["venues"] else "")
             + "소장 자료 기준이며 전체 출판물의 분포로 일반화하기 어려움.")
    if (papers and len(query["years"])==1 and re.search(r"동향|변화|추이|흐름|trends?",question,re.I)
            and not re.search(r"년\s*(?:만|한정)|비교\s*(?:없이|제외)",question)):
        target=query["years"][0]
        baseline,_=_select(corpus,view,{**query,"years":[target-1,target+1]},records)
        by_year=Counter(p["year"] for p in baseline)
        if by_year:
            context["year_counts"]={**dict(by_year),str(target):len(papers)}
            counts_text=" · ".join(f"{y}년 {by_year[y]:,}편" for y in sorted(by_year))
            scope+=f" 같은 조건으로 확인한 인접 연도 자료는 {counts_text}임. 본문과 분석 목록은 {target}년에 한정함."
        else:
            scope+=" 같은 조건의 인접 연도 논문이 없어 증감 판단을 유보함."
    sources[0]["text"]=scope
    corpus_rows = [dict(node_id=p["id"],label=p["title"],url=p["url"],year=p["year"],group=p["group"],
                        sub=p["sub"],track=p["track"],venue=p["venue"],secondary=p["secondary"])
                   for p in sorted(papers,key=lambda p:(p["group"],p["sub"],p["year"],p["title"]))]
    context.update(retrieval="research-landscape",landscape_label=label,screening=dict(counts),matched_count=len(papers),
                   retrieved_nodes=len(sources)-1,groups=summaries,corpus=corpus_rows,embedded=len(vectors),concise=concise)
    return sources,citations,context
