"""Population retrieval for science surveys. No network, writes, or query-supplied paths."""
from __future__ import annotations

from collections import Counter, defaultdict
from functools import lru_cache
import json
import math
from pathlib import Path
import re
import unicodedata
from urllib.parse import unquote

if __package__:
    from . import period, works, research, answer_text, review_passages
else:
    import period
    import works
    import research
    import answer_text
    import review_passages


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
    years = sorted(map(int, period.explicit(question)))
    track = _track(question)
    return dict(venues=venues, science=science, fields=fields, subjects=subjects, years=years, track=track)


def _track(question):
    track = ""
    if re.search(r"본회(?:의)?|본\s*학회|메인\s*트랙|워크[숍샵]\s*제외|main (?:track|conference)", question, re.I) and not re.search(r"워크[숍샵].{0,6}(?:포함|함께|비교)|(?:및|와)\s*워크[숍샵]",question):
        track = "본회의"
    elif re.search(r"워크[숍샵]|workshop", question, re.I) and not re.search(r"본회|포함|비교|main track", question, re.I):
        track = "워크숍"
    return track


def _file_revision(path):
    """Invalidate cached content on in-place edits and timestamp-preserving replacements."""
    info = path.stat()
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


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
        return _read_header(path, _file_revision(path))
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
    sections = defaultdict(list)
    for key, _, body in review_passages.blocks(raw):
        if key not in {"essence", "how", "achievement", "limitation", "originality"}:
            continue
        for line in body.splitlines():
            if not line.strip() or line.lstrip().startswith(("!", "*Fig", "|", "<", "![", "http")):
                continue
            line = re.sub(r"^(?:\d+\.\s*|[-*]\s+)", "", line.strip()).replace("**", "")
            if line and not re.search(r"\[[GS]\d+\]|(?:\.{3}|…)$", line):
                sections[key].append(line)
    return tuple(" ".join(sections[k]) for k in ("essence","achievement","how","limitation","originality"))


@lru_cache(maxsize=8192)
def _review(path, stamp):
    with path.open(encoding="utf-8") as stream:
        return _sections(stream.read(64000))


def _record(corpus, node):
    path, url = corpus._review_path(node)
    if path:
        try:
            summary, result, method, limit, _ = _review(path, _file_revision(path))
            if result or summary:
                return (summary, result, method, limit), url
        except (OSError, UnicodeError):
            pass
    return None, None


def _originality(corpus, paper):
    """The review's own originality notes, the evidence for a representative's originality."""
    path, _ = corpus._review_path({"slug": paper.get("slug", "")})
    if path:
        try:
            return _review(path, _file_revision(path))[4]
        except (OSError, UnicodeError):
            pass
    return ""


def _classify(title, content):
    summary, result, method, _ = content
    match = _classify_fields(title, summary, result[:400], method[:300])
    return (match[0], match[1], list(match[2])) if match else None


@lru_cache(maxsize=8192)
def _classify_fields(title, summary, result, method):
    """Reuse unchanged review classifications across overlapping topic comparisons."""
    if re.search(r"humanoid|home assistants?|robot (?:learning|navigation|manipulation)|robotic control",title,re.I):
        return None
    score = Counter()
    topics = {}
    for domain, sub, pattern in PATTERNS:
        points = 6 * bool(pattern.search(title)) + 3 * bool(pattern.search(summary))
        # With a summary, result and method together cannot reach the
        # three-point threshold. Keep the fallback for missing summaries.
        if summary and not points:
            continue
        points += bool(pattern.search(result)) + bool(pattern.search(method))
        if points >= 3 or (not summary and points):
            score[domain] += points
            if domain not in topics or topics[domain][0] < points:
                topics[domain] = (points, sub)
    if not score:
        return None
    best = max(score, key=score.get)
    return best, topics[best][1], tuple(k for k in score if k != best and score[k]>=6)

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
    # The first round takes one paper per nonempty subgroup, so later
    # groups cannot contribute when a comparison requests a single example.
    for name, rows in sorted(subgroups.items(),key=lambda x:(-len(x[1]),x[0]))[:limit]:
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
            # A paper presented in a given edition may be published later.
            # Require the venue evidence to agree with that edition when it states a year.
            edition = query.get("meeting_year")
            if edition and (not period.YEAR.fullmatch(year) or int(year) < edition):
                continue
            header = _header(corpus,node)
            candidates = []
            for name in venues:
                publication = venue if kind!="preprint" or re.search(r"proceedings|conference|workshop",venue,re.I) else ""
                track, yr = _venue(node, publication, str(edition) if edition else year, header, name)
                if track:
                    candidates.append((name,track,yr))
            if not candidates:
                if not any(_alias(VENUES[v]).search(venue) for v in venues):
                    continue
                candidates.append((venues[0],"발표 미확인", year))
            name, track, venue_year = min(candidates, key=lambda x:x[1] not in ("워크숍","본회의"))
            if edition:
                if venue_year != str(edition):
                    continue
            else:
                year = venue_year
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
        if not match and query.get("venue_only"):
            match = ("기타 분야", "분야 미확인", [])
        if (not match or query["fields"] and not query["fields"].intersection([match[0],*match[2]])
                or query["subjects"] and not any(pat.search(title+" "+content[0]) for _,_,pat in query["subjects"])):
            counts["분야 미확인"]+=1
            continue
        group, sub, secondary = match
        eligible.append(dict(id=key, slug=slug, title=title, year=year, venue=name, track=track,
                             group=group, sub=sub, secondary=secondary, content=content, url=url,
                             doi=re.sub(r"^https?://(?:dx\.)?doi.org/","",node.get("doi","").casefold())))
    rows, seen = [], set()
    for p in sorted(eligible,key=lambda p:(p["track"]=="워크숍", -sum(map(bool,p["content"])),p["id"])):
        work = works.key(view["nodes"][p["id"]])
        if work in seen:
            counts["중복"] += 1
            continue
        seen.add(work)
        rows.append(p)
    return rows,counts


# Zoom in only after screening. These are research questions within a field,
# not extra search terms that could broaden the original population.
AGENT_TASKS = {
    "오류 검증과 감사": {
        "연구 과정 감사": r"audit\w*|hidden attempts|연구 과정 감사",
        "결과 검증과 재현": r"verif(?:ication|ying)|reproducib\w+|재현성|경쟁 가설",
    },
    "평가 지표의 타당성": {
        "과학적 추론 평가": r"measur\w+|evaluat\w+|assess\w+|proxy measures|대리 지표",
        "증거와 판단의 충돌": r"contradict\w+|conflict|hallucinat\w+|편향|환각|모순",
    },
    "탐색 전략과 비용": {
        "탐색과 자원 배분": r"search (?:strateg\w+|dynamics|length|budget)|sampling|surrogate|bayesian optimi\w+|탐색 전략|탐색 비용",
        "학습과 도구 활용": r"imitation|reinforcement learning|tool[- ]augmented|모방 학습",
    },
    "연구 기반과 협업": {
        "연구 지식 관리": r"infrastructure|database|knowledge graph|데이터베이스|지식 그래프",
        "협업과 역할 분담": r"social dynamics|agent networks?|collaborat\w+|human[- ](?:ai|in)|협업|역할 분담",
    },
    "자율 발견 시스템": {
        "발견 절차의 설계": r"autonomous|agentic discovery|self[- ]reflection|meta[- ]reflection|end[- ]to[- ]end|자율적? 발견",
        "설명 가능한 발견": r"explainable|interpretable|설명 가능한",
    },
}
AGENT_PATTERNS = [(name, task, _alias(expr)) for name, tasks in AGENT_TASKS.items() for task, expr in tasks.items()]
AGENT_QUESTIONS = {
    "오류 검증과 감사": "어디서 오류가 생겼나?",
    "평가 지표의 타당성": "점수가 무엇을 보여주나?",
    "탐색 전략과 비용": "어디에 자원을 쓸까?",
    "연구 기반과 협업": "지식을 어떻게 공유할까?",
    "자율 발견 시스템": "어디까지 맡길 수 있나?",
}


def _refine(papers):
    if len(papers)<2 or len({p["group"] for p in papers})!=1:
        return
    if len({p["sub"] for p in papers})>1:
        for p in papers:
            p["group"], p["secondary"] = p["sub"], []
        return
    if papers[0]["sub"]!="연구 에이전트와 평가":
        return
    for p in papers:
        # Prefer the task in the title to a passing mention in a review.
        matches = [(name, task) for name,task,pat in AGENT_PATTERNS if pat.search(p["title"])]
        if not matches:
            matches = [(name, task) for name,task,pat in AGENT_PATTERNS if pat.search(p["content"][0])]
        p["group"], p["sub"] = matches[0] if matches else ("기타 연구 과제",p["sub"])
        p["secondary"] = list(dict.fromkeys(name for name,_ in matches if name!=p["group"]))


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
        if not query["venues"]:
            return None
        # A venue-only question still needs actual acceptance and track evidence.
        query["venue_only"] = True
    label = " · ".join(query["venues"]) or query.get("journal") or ""
    label = " · ".join(filter(None, (context.get("filter_label"),label))) or "전체 KG"
    org = research._intent(view, question, context.get("selected_id"))
    if org and not org[1]:
        context.update(retrieval="research-landscape", plan_error=org[0], landscape_label="선택할 기관")
        return [], [], context
    if org:
        query["affiliated"], _ = research._publications(view, org[1])
        label += " · " + org[0]
    if query["track"]:
        label += " " + query["track"]
    if re.search(r"년\s*(?:부터|이후|이전|까지)|\bsince\s*\d{4}", question, re.I) and len(query["years"]) == 1:
        query["years"] = []
    papers, counts = _select(corpus,view,query,records)
    window = period.resolve(question, [p["year"] for p in papers], context)
    if window is not None:
        query["years"] = list(map(int, window))
        papers = [p for p in papers if p["year"] in window]
        label += " " + period.describe(context).strip()
    root = label if query.get("venue_only") else "AI Scientist" if re.search(r"AI[ -]Scientists?",question,re.I) else (
        papers[0]["group"] if papers and all(p["group"]==papers[0]["group"] for p in papers) else "AI for Science")
    exclusions = ", ".join(f"{k} {v:,}편" for k,v in counts.items() if k!="candidates" and v)
    lead = (f"소장 자료 중 {label} 후보 {counts['candidates']:,}편을 검토. "
            + (f"{exclusions} 제외. " if exclusions else ""))
    tail = (("학회 표기와 채택 정보를 기준으로 하며 현장 발표 여부는 미확인. " if query["venues"] else
             "토픽 수록과 학회 채택 여부는 별개. " if context.get("filter_topics") else "")
            + "소장 자료 기준이며 전체 출판물의 분포로 일반화하기 어려움.")
    if (papers and len(query["years"])==1 and not period.RECENT.search(question) and re.search(r"동향|변화|추이|흐름|trends?",question,re.I)
            and not re.search(r"년\s*(?:만|한정)|비교\s*(?:없이|제외)",question)):
        target=query["years"][0]
        baseline,_=_select(corpus,view,{**query,"years":[target-1,target+1]},records)
        by_year=Counter(p["year"] for p in baseline)
        if by_year:
            context["year_counts"]={**dict(by_year),str(target):len(papers)}
            counts_text=" · ".join(f"{y}년 {by_year[y]:,}편" for y in sorted(by_year))
            tail+=f" 같은 조건으로 확인한 인접 연도 자료는 {counts_text}임. 본문과 분석 목록은 {target}년에 한정함."
        else:
            tail+=" 같은 조건의 인접 연도 논문이 없어 증감 판단을 유보함."
    return _assemble(corpus, view, question, context, papers, counts, label=label, root=root,
                     axis=_axis(question, "domain"), lead=lead, basis="제목과 리뷰에서 선별한", tail=tail)


# Method families for surveys that ask for methods instead of scientific fields. Scored like
# DOMAINS from the title, the review summary and the method section; data and benchmark work
# comes last so a modelling paper that merely releases data keeps its modelling family.
METHODS = {
    "파운데이션 모델과 표현 학습": {
        "파운데이션 모델": r"foundation models?|(?:protein|dna|rna|genomic|single-cell) language models?|파운데이션\s*모델|기반\s*모델",
        "자기지도 사전학습": r"pre-?train\w*|self-?supervised|masked (?:\w+ )?model\w*|contrastive|사전\s*학습|자기\s*지도|대조\s*학습",
        "표현과 토큰화": r"representation learning|embeddings?|tokeni[sz]\w*|latent (?:space|representations?)|표현\s*학습|토큰화|임베딩",
    },
    "생성 모델 기반 설계": {
        "확산·흐름 생성": r"diffusion|flow[- ]matching|score[- ]based|schr(?:ö|oe?)dinger bridges?|stochastic bridges?|확산\s*모델|흐름\s*정합",
        "생성 설계": r"generative|inverse design|de novo|autoregressive generat\w+|(?:sequence|protein|molecular|cdr|antibody|nanobody|materials?) design|"
                     r"생성\s*모델|역설계|설계\s*생성",
    },
    "물리 법칙과 대칭 반영 학습": {
        "연산자·PDE 학습": r"neural operators?|operator learning|pdes?|partial differential|physics[- ]informed|pinns?|신경\s*연산자|편미분",
        "대칭·보존 구조": r"equivariant|e\(3\)|se\(3\)|symmetr\w+|conservation laws?|energy conservation|hamiltonian|symplectic|lagrangian|등변|대칭성|보존\s*법칙",
    },
    "시뮬레이션 대리모델과 가속": {
        "원자간 퍼텐셜": r"interatomic|machine[- ]learn\w* (?:force fields?|potentials?)|mlips?|force fields?|원자\s*간\s*퍼텐셜",
        "대리·에뮬레이터": r"surrogates?|emulat\w+|reduced[- ]order|simulation acceleration|accelerat\w+ simulations?|대리\s*모델|에뮬레이터",
        "미분 가능 시뮬레이션·폐쇄 모델": r"differentiable (?:simulat\w+|physics|programming)|inverse model\w*|closures?|energy minimi[sz]ation|"
                                  r"physics simulations?|sim2real|미분\s*가능|역모델|폐쇄\s*모델",
    },
    "불확실성·탐색·최적화": {
        "불확실성 정량화": r"uncertaint\w+|evidential|calibrat\w+|conformal|불확실성",
        "능동학습·최적화": r"active learning|bayesian optimi[sz]\w*|adaptive sampling|directed evolution|reinforcement learning|능동\s*학습|베이지안\s*최적화|강화\s*학습",
        "스크리닝": r"screening|스크리닝",
    },
    "해석·인과·지식 추출": {
        "해석 가능성": r"interpretab\w+|explainab\w+|mechanistic|sparse autoencoders?|해석\s*가능|설명\s*가능",
        "인과·기호 발견": r"causal\w*|symbolic regression|equation discovery|governing equations?|인과|기호\s*회귀|지배\s*방정식",
    },
    "멀티모달 통합과 언어 모델 활용": {
        "다중 모달·오믹스 통합": r"multi-?modal|multi-?omics?|cross-?modal|vision[- ]language|멀티\s*모달|다중\s*모달|멀티\s*오믹스",
        "LLM 활용": r"large language models?|llms?|(?<!protein )(?<!dna )(?<!rna )(?<!genomic )(?<!single-cell )language models?|"
                   r"retrieval[- ]augmented|대규모\s*언어\s*모델",
    },
    "신경망 구조와 효율화": {
        "트랜스포머·그래프 구조": r"transformers?|graph neural networks?|gnns?|message passing|state[- ]space models?|in-context learning|"
                             r"spiking neural|트랜스포머|그래프\s*신경망",
        "경량·효율화": r"lightweight|compression|distillation|low[- ]latency|streaming|경량|효율화|압축",
    },
    "데이터셋·벤치마크와 검증 체계": {
        "벤치마크": r"benchmarks?|leaderboards?|벤치마크",
        "데이터셋 구축": r"datasets?|corpus|corpora|데이터셋",
        "평가 방법": r"evaluation (?:framework|protocol|suite)|systematic evaluation|failure modes?|평가\s*(?:체계|프레임워크)",
        "검증·식별 가능성": r"verif\w+|identifiab\w+|certif\w+|null test\w*|검증\s*(?:체계|방법|가능)|식별\s*가능",
    },
}
METHOD_PATTERNS = [(family, sub, _alias(expr)) for family, subs in METHODS.items() for sub, expr in subs.items()]
METHOD_AXIS = re.compile(r"방법론|(?:방법|기법|접근\s*방식)\s*(?:별|중심|위주)|(?:분야|주제|과학)[^.,\n]{0,14}나누지\s*말|"
                         r"\bby method|methodolog", re.I)
FIELD_AXIS = re.compile(r"(?:분야|주제)\s*별")
DETAIL = re.compile(r"상세|자세|구체|심층|깊이\s*있|detailed|in[- ]depth", re.I)
# chat.py rejects an answer with more than 40 claims; every reviewed paper is one claim.
REVIEW_BUDGET = 40


def _axis(question, default):
    if METHOD_AXIS.search(question):
        return "method"
    return "domain" if FIELD_AXIS.search(question) else default


def _method(title, content):
    summary, _, method, _ = content
    score, best = Counter(), {}
    for family, sub, pattern in METHOD_PATTERNS:
        points = 6*bool(pattern.search(title)) + 3*bool(pattern.search(summary)) + 2*bool(pattern.search(method[:600]))
        if points:
            score[family] += points
            if family not in best or best[family][0] < points:
                best[family] = (points, sub)
    if not score:
        return "기타 방법", "방법 미분류", []
    order = list(METHODS)
    family = max(score, key=lambda k: (score[k], -order.index(k)))
    return family, best[family][1], [k for k in score if k != family and score[k] >= 6]


def _budget(groups, total, concise, detailed):
    """Reviewed papers per group: all of a small survey, otherwise a share of the claim budget."""
    if total <= REVIEW_BUDGET:
        return {name: len(members) for name, members in groups.items()}
    if concise:
        return {name: 1 for name in groups}
    cap = REVIEW_BUDGET if detailed else min(REVIEW_BUDGET, 5*len(groups))
    quota = {name: 1 for name in groups}
    left = cap - len(groups)
    if left > 0:
        room = {name: len(members)-1 for name, members in groups.items()}
        share = {name: left*len(members)/total for name, members in groups.items()}
        for name in groups:
            quota[name] += min(room[name], int(share[name]))
        left = cap - sum(quota.values())
        for name in sorted(groups, key=lambda n: (-(share[n]-int(share[n])), -len(groups[n]), n)):
            if left <= 0:
                break
            if quota[name] < len(groups[name]):
                quota[name] += 1
                left -= 1
    return quota


def _assemble(corpus, view, question, context, papers, counts, *, label, root, axis, lead, basis, tail):
    if axis == "method":
        for p in papers:
            p["group"], p["sub"], p["secondary"] = _method(p["title"], p["content"])
    else:
        _refine(papers)
    groups=defaultdict(list)
    for p in papers:
        groups[p["group"]].append(p)
    vectors = _vectors(corpus,papers) if papers else {}
    concise = bool(re.search(r"간단|간략|한\s*줄|짧게|요점만|핵심만|brief|short",question,re.I))
    quota = _budget(groups, len(papers), concise, bool(DETAIL.search(question)))
    # When the detailed comparison cannot cover every paper, the model first reads a short card
    # of every review and chooses what to analyse in detail. The server never samples for it.
    triage = sum(quota.values()) < len(papers)
    # A method survey reads how and what was found; a field survey reads the question first.
    sizes = (300,650,650,250) if axis == "method" else (420,540,260,310)
    sources=[dict(id="G1",title=label+" 선별과 분류",text="")]
    citations=[dict(id="G1",kind="graph",node_id=None,label=sources[0]["title"],in_scope=True)]
    summaries=[]
    for group,members in sorted(groups.items(), key=lambda i:(-len(i[1]),i[0])):
        # A representative is an editorial choice, not the citation boundary.
        ranked=_representatives(members,vectors,view["adjacent"],len(members))
        all_refs=[]
        refs=[]
        for p in ranked:
            sid="G"+str(len(citations)+1)
            all_refs.append(sid)
            p["ref"]=sid
            summary, result, method, limit = p["content"]
            lines = (summary, result, method, limit) if axis != "method" else (summary, method, result, limit)
            parts = [_short(line,size) for line,size in zip(lines,sizes)]
            excerpt = "\n".join(v for v in parts if v) or (summary or result)
            entry = dict(id=sid, title=p["title"], text=excerpt, group=group, sub=p["sub"],
                         track=p["track"], year=p["year"], venue=p["venue"],
                         originality=_short(_originality(corpus, p), 420))
            if triage:
                entry["card"] = _card(p, axis)
                sources.append(entry)
            elif len(refs)<quota[group] and len(excerpt)<=5000:
                refs.append(sid)
                if len(refs) == 1:
                    # The flow's representative paper; the detail call also states its contribution.
                    entry["lead"] = True
                sources.append(entry)
            publication=" · ".join(dict.fromkeys([p["venue"],p["track"]]))
            reference=" · ".join(filter(None,[p["year"],publication,p["title"]]))
            citations.append(dict(id=sid, kind="paper", node_id=p["id"], label=reference, url=p["url"],
                                  date=p["year"], publication=publication, group=group, sub=p["sub"],
                                  representative=refs==[sid], in_scope=p["id"] in view["view_nodes"]))
        summaries.append(dict(name=group,count=len(members),subtopics=dict(Counter(p["sub"] for p in members).most_common()),
                              refs=refs,all_refs=all_refs,quota=quota[group],question=AGENT_QUESTIONS.get(group,""),
                              tracks=dict(Counter(p["track"] for p in members))))
    tracks = Counter(p["track"] for p in papers)
    coverage = " · ".join(f"{k} {v:,}편" for k,v in tracks.items())
    criterion = "주된 방법론" if axis == "method" else "주된 연구 질문"
    selection = (f"모델이 {len(papers):,}편의 리뷰 요약을 모두 검토해 흐름별 개관을 쓰고 상세 분석 논문을 선정. "
                 f"리뷰 비교 {sum(quota.values())}편, 흐름별 대표 논문 {len(groups)}편, 참고문헌 {len(papers)}편. "
                 "한 흐름을 나눠 검토한 경우 전체 후보의 질문 적합성·검증 근거·모델 추천 순위를 대조해 대표 논문을 선정. " if triage else
                 f"리뷰 비교 {len(sources)-1}편, 흐름별 대표 논문 {len(groups)}편, 참고문헌 {len(papers)}편. "
                 "대표 논문은 각 흐름에서 가장 흔한 세부 과제의 주제 유사도, 관련 논문 연결, 리뷰 충실도를 기준으로 선정. ")
    scope = (lead
             + (f"{basis} {len(papers):,}편({coverage})을 {criterion}에 따라 {len(groups)}개 흐름으로 분류. " + selection
                if papers else "요청한 조건과 과학 과제를 확인할 수 있는 논문이 없음. ")
             + tail)
    sources[0]["text"]=scope
    corpus_rows = [dict(node_id=p["id"],label=p["title"],url=p["url"],year=p["year"],group=p["group"],
                        sub=p["sub"],track=p["track"],venue=p["venue"],secondary=p["secondary"],ref=p["ref"],
                        detail=not triage)
                   for p in sorted(papers,key=lambda p:(p["group"],p["sub"],p["year"],p["title"]))]
    context.update(retrieval="research-landscape",landscape_label=label,screening=dict(counts),matched_count=len(papers),
                   retrieved_nodes=sum(quota.values()) if triage else len(sources)-1,groups=summaries,corpus=corpus_rows,
                   embedded=len(vectors),concise=concise,map_root=root,axis=axis)
    if triage:
        context["triage"] = dict(quota=quota)
    return sources,citations,context


def _card(p, axis):
    """What the full review pass reads for one paper: its task, method and main result."""
    summary, result, method, _ = p["content"]
    lines = (_short(summary, 240), _short(method, 200) if axis == "method" else "", _short(result, 240))
    return f"{p['sub']} · {p['title']}\n" + "\n".join(v for v in lines if v)


def reviewed(sources, citations, context, review):
    """Apply the model's full review: every paper was read, each flow keeps exactly its quota of picks."""
    quota = context["triage"]["quota"]
    pool = {s["id"]: s for s in sources[1:]}
    notes = review["notes"]
    if set(notes) != set(pool) or any(not isinstance(note, str) or not note.strip() for note in notes.values()):
        raise ValueError("a paper was not reviewed")
    chosen = []
    for g in context["groups"]:
        item = review["groups"][g["name"]]
        picks = item["picks"]
        if len(picks) != quota[g["name"]] or len(set(picks)) != len(picks) or not set(picks) <= set(g["all_refs"]):
            raise ValueError("bad selection")
        g.update(refs=picks, overview=item["overview"],
                 overview_refs=[k for k in dict.fromkeys(item["overview_refs"]) if k in g["all_refs"]])
        chosen += picks
    selected = set(chosen)
    leads = {g["refs"][0] for g in context["groups"]}
    for c in citations:
        if c["kind"] == "paper":
            c["representative"] = c["id"] in leads
    for row in context["corpus"]:
        row.update(note=notes[row["ref"]], detail=row["ref"] in selected)
    del context["triage"]
    context["reviewed"] = len(pool)
    return [sources[0], *({k: v for k, v in pool[sid].items() if k != "card"} for sid in chosen)], citations


LIST_LINK = re.compile(r"/papers/([^/?#]+)/")


def _fold(text):
    return " ".join(unicodedata.normalize("NFC", text).casefold().split())


def _heading_label(title):
    return re.sub(r"\s*\d[\d,]*\s*편\s*$", "", title).strip()


def _named(label, question):
    """A heading the question names: the whole label, or one language of a bilingual label."""
    label = _fold(label)
    variants = {label}
    bilingual = re.fullmatch(r"([^a-z]*[가-힣][^a-z]*?)\s+([a-z].*)", label)
    if bilingual:
        variants |= {bilingual[1].strip(), bilingual[2].strip()}
    for value in variants:
        korean = re.search(r"[가-힣]$", value)
        if len(value) < (2 if korean else 4):
            continue
        # A short Korean heading such as 실험 or 화학 is also an ordinary word (실험 결과, 화학 반응);
        # it names the heading only when used as a category.
        after = (r"""['"’”]?\s*(?:분야|부문|분류|항목|유형|계열|연구|논문|으로\s*분류|로\s*분류|만)""" if korean and len(value) <= 3 else
                 "" if korean else r"s?(?![a-z0-9])")
        if re.search(r"(?<![\w])" + re.escape(value) + after, question):
            return True
    return False


def _definition(text, label):
    """The attached page's own wording for the category, if it defines it."""
    # A legend entry reads "<label><definition>", with or without a line break between them.
    for match in re.finditer(re.escape(label) + r"[ \t]*\n?[ \t]*([가-힣][^\n]{19,400})", text):
        return " ".join(answer_text.sentences(match[1].strip())[:2])
    return ""


def listed(corpus, view, question, context, files):
    """Survey the papers an attached list page files under the category the question names.

    The page decides the population; links are matched to KG papers and never followed."""
    if not SURVEY.search(question):
        return None
    folded = _fold(question)
    nodes = view["nodes"]
    by_slug, by_title = {}, {}
    for key, node in nodes.items():
        if node.get("kind") == "paper":
            by_slug[unicodedata.normalize("NFC", node.get("slug", ""))] = key
            by_title[re.sub(r"\W+", "", node.get("label", "").casefold())] = key
    for file in files:
        items, unmatched = [], set()
        for item in file.get("outline") or ():
            link = LIST_LINK.search(item["href"])
            key = by_slug.get(unicodedata.normalize("NFC", unquote(link[1]))) if link else None
            title = re.sub(r"\W+", "", item["text"].casefold())
            key = key or (by_title.get(title) if len(title) >= 8 else None)
            path = [_heading_label(h) for h in item["path"]]
            if key and path:
                items.append((key, path))
            elif link and path:
                unmatched.add((link[1], tuple(path)))
        labels = {label for _, path in items for label in path if _named(label, folded)}
        if not labels:
            continue
        best = max(len(labels & set(path)) for _, path in items)
        keys = list(dict.fromkeys(k for k, path in items if len(labels & set(path)) == best))
        chosen = sorted({label for k, path in items if len(labels & set(path)) == best for label in labels & set(path)})
        missing = sum(1 for _, path in unmatched if len(labels & set(path)) == best)
        topics = " ".join(context.get("filter_topics") or ())
        venue = next((name for name, pattern in VENUES.items() if _alias(pattern).search(question + " " + topics)), None)
        records = research._metadata(corpus.root, {nodes[k].get("slug") for k in keys})
        counts, papers = Counter(candidates=len(keys)), []
        for key in keys:
            node = nodes[key]
            slug = node.get("slug", "")
            content, url = _record(corpus, node)
            if not content:
                counts["리뷰 미확인"] += 1
                continue
            date, published, kind = records.get(slug, ("", "", ""))
            year = (date or node.get("date", ""))[:4]
            if venue:
                publication = published if kind != "preprint" or re.search(r"proceedings|conference|workshop", published, re.I) else ""
                track, year = _venue(node, publication, year, _header(corpus, node), venue)
                name, track = venue, track or "발표 미확인"
            else:
                name, track = published or "소장 자료", "프리프린트" if kind == "preprint" else "소장 자료"
            field = _classify(node["label"], content)
            papers.append(dict(id=key, slug=slug, title=node["label"], year=year, venue=name, track=track,
                               group=field[0] if field else "기타 분야", sub=field[1] if field else "분야 미확인",
                               secondary=field[2] if field else [], content=content, url=url))
        names = " · ".join(chosen)
        label = " · ".join(filter(None, (context.get("filter_label"), "첨부 분류 " + names)))
        definition = " ".join(filter(None, (_definition(file.get("text", ""), name) for name in chosen)))
        lead = (f"첨부 자료 '{file['name']}'에서 '{names}'(으)로 분류한 논문 {len(keys)+missing:,}편을 대상으로 함"
                + (f", 이 중 {missing:,}편은 KG에서 찾지 못함" if missing else "") + ". "
                + (f"첨부 자료의 분류 정의: {definition} " if definition else "")
                + (f"리뷰 미확인 {counts['리뷰 미확인']:,}편 제외. " if counts["리뷰 미확인"] else ""))
        tail = ("분류는 첨부 자료를 따르며 흐름 구분은 제목과 리뷰 요약의 표현으로 서버가 계산함. "
                + ("학회 표기와 채택 정보로 확인한 발표 구분이며 현장 발표 여부는 미확인. " if venue else ""))
        context["attachments"] = [dict(name=file["name"], chars=file.get("chars", 0), partial=False)]
        return _assemble(corpus, view, question, context, papers, counts, label=label, root=names,
                         axis=_axis(question, "method"), lead=lead, basis="KG 리뷰를 확인한", tail=tail)
    return None
