"""Turn a completed, cited KG answer into an ai4s-policy-report draft locally."""

from __future__ import annotations

import base64
import io
import json
import os
import re
import subprocess
import tempfile
import zipfile
from datetime import date
from pathlib import Path

if __package__:
    from . import answer_text, answer_title, paper_refs, review_figures, review_passages
else:
    import answer_text
    import answer_title
    import paper_refs
    import review_figures
    import review_passages

ROOT = Path(__file__).resolve().parents[1]
AI4S = Path(os.environ.get("AI4S_ROOT", ROOT.parent / "ai4s")).expanduser()
PYTHON = AI4S / ".venv/bin/python"
SKILL = Path(
    os.environ.get("AI4S_POLICY_REPORT_DIR", Path.home() / ".gjc/agent/skills/ai4s-policy-report")
).expanduser()
BUILD = SKILL / "scripts/build_report.py"
CITE = re.compile(r"\[(G\d+)\]")
LINK = review_passages.ADDRESS


class OutputError(Exception):
    """A user-safe explanation. Never return raw engine logs."""


def clean(text):
    text = re.sub(r"[\x00-\x08\x0b-\x1f\ud800-\udfff\ufffe\uffff]", "", str(text))
    text = LINK.sub("", text)
    return " ".join(re.sub(r"\[S\d+[^\]]*\]", "", text.replace("**", "")).split())


# The centre lint (DA_ENDING in ai4s-policy-report) rejects '~다' before a stop or a line end anywhere in a
# block, not only at its end: '…했다.)' stays one sentence for the splitter but fails the build.
_DA_ENDING = re.compile(r"(?:습니다|니다|[가-힣]다)(?=\s*(?:[.!?]|$))", re.M)


def _no_da(text):
    """Nominalise every clause the centre lint would reject, keeping the text around it."""
    parts, start = [], 0
    for match in _DA_ENDING.finditer(text):
        parts.append(answer_text.report_phrase(text[start:match.end()]))
        start = match.end()
    return "".join(parts) + text[start:] if parts else text


def nominal(text):
    text = _no_da(answer_text.report_phrase(clean(text)))
    return (
        re.sub(
            r"(?<!\d)20(\d{2})[-./](\d{1,2})(?:[-./](\d{1,2}))?",
            lambda m: "'" + ".".join(x for x in m.groups() if x) + ".",
            text,
        )
        or "미확인"
    )


def table_row(cells):
    # The first statement is the same standalone result as the compact browser table.
    # The complete discussion follows in the body. Never cut a word to fit a column.
    return [
        _no_da(clean(cells[0])) or "미확인",
        *[nominal(parts[0]) if (parts := answer_text.sentences(value)) else "미확인" for value in cells[1:]],
    ]


def _sentences(text):
    if not isinstance(text, str):
        return []
    text = CITE.sub("", clean(text))
    return [nominal(sentence) for sentence in answer_text.sentences(text)]


LANDSCAPE_OUTLINE = (
    ("overview", "개관"),
    ("motivation", "동기"),
    ("approach", "접근"),
    ("result", "결과"),
    ("limit", "한계"),
)
REPORT_IMAGE_SIZE = (1600, 900)


def _valid_refs(refs, sid):
    if not isinstance(refs, (list, tuple)):
        return []
    return list(dict.fromkeys(ref for ref in refs if isinstance(ref, str) and ref in sid))


def _landscape_cell(value):
    text = clean(CITE.sub("", value)) if isinstance(value, str) else ""
    return text or "미확인"


def _landscape_outline_bullet(label, statements, mark, sid):
    points = []
    for statement in statements if isinstance(statements, list) else []:
        if not isinstance(statement, dict):
            continue
        text = _sentences(statement.get("text", ""))
        refs = _valid_refs(statement.get("refs", []), sid)
        if not text or not refs:
            continue
        citation = mark(refs)
        points.extend(sentence + citation for sentence in text)
    if not points:
        return None
    return dict(
        type="bullet",
        label=label,
        text=points[0],
        items=[dict(kind="dash", label="", text=point) for point in points[1:]],
    )


def _landscape_branch_items(branches, mark, sid):
    items = []
    for branch in branches if isinstance(branches, list) else []:
        if not isinstance(branch, dict):
            continue
        refs = _valid_refs(branch.get("refs", []), sid)
        citation = mark(refs) if refs else ""
        text = _sentences(branch.get("text", ""))
        if text and refs:
            items.extend(dict(kind="dash", label="", text=sentence + citation) for sentence in text)
        raw_note = branch.get("note", "")
        note = clean(CITE.sub("", raw_note)) if isinstance(raw_note, str) else ""
        if note:
            note = note if note.startswith("※") else "※ " + note
            if not refs:
                note = "※ 근거 미확인: " + note.removeprefix("※ ")
            items.append(dict(kind="note", label="", text=note + citation))
    return items


def _landscape_family_bullet(group, row, flow_column, mark, sid, fallback_ref):
    cells = row.get("cells", []) if isinstance(row, dict) else []
    raw_name = group.get("title", "")
    name = (clean(CITE.sub("", raw_name)) if isinstance(raw_name, str) else "") or (
        clean(cells[flow_column]) if flow_column < len(cells) else "미확인"
    )
    count = group.get("count")
    if type(count) is not int or count < 0:
        value = cells[1] if len(cells) > 1 and isinstance(cells[1], str) else ""
        match = re.search(r"([\d,]+)\s*편", value)
        count = int(match[1].replace(",", "")) if match else None
    count_label = f"{count:,}편" if count is not None else "미확인편"
    refs = _valid_refs(row.get("refs", []) if isinstance(row, dict) else [], sid)
    if not refs:
        refs = _valid_refs(group.get("refs", []), sid) or _valid_refs(group.get("all_refs", []), sid)
    if not refs and fallback_ref:
        refs = [fallback_ref]
    citation = mark(refs) if refs else ""
    text = citation
    items = _landscape_branch_items(group.get("branches", []), mark, sid)
    return dict(type="bullet", label=f"{name}: {count_label}", text=text, items=items)


def _representative_block(group, citations, mark, sid):
    """The flow's representative paper: its Elsevier reference, then (기여점) and (독창성)."""
    example = group.get("example") if isinstance(group.get("example"), dict) else {}
    citation_by_id = {item.get("id"): item for item in citations if isinstance(item, dict)}
    candidates = [group.get("representative"), example.get("ref"), *group.get("refs", []),
                  *group.get("all_refs", [])]
    ref = next((candidate for candidate in candidates if candidate in sid), None)
    if not ref:
        return dict(type="box", label="", text="대표 논문 정보 미확인 (인용 근거 없음)")

    item = citation_by_id.get(ref, {})
    example = example if example.get("ref") in (None, ref) else {}
    bib = item.get("bibliography") or {}
    raw_title = example.get("title", "")
    title = CITE.sub("", clean(raw_title)) if isinstance(raw_title, str) else ""
    # The reference is printed as in the bibliography; only its closing period gives way to the mark.
    reference = clean(bib.get("text") or "") or title or clean(item.get("label") or "") or "제목 미확인"
    citation = mark([ref])
    items = []
    for key, label in (("contribution", "기여점"), ("originality", "독창성")):
        for n, sentence in enumerate(_sentences(example.get(key, ""))):
            items.append(dict(kind="dash", label="" if n else label, text=sentence + citation))
    if not items:
        raw_text = example.get("text", "")
        text = raw_text if isinstance(raw_text, str) and raw_text.strip() else item.get("excerpt", "")
        items = [dict(kind="dash", label="", text=sentence + citation) for sentence in _sentences(text)]
    if not items:
        items = [dict(kind="dash", label="", text="인용 텍스트 미확인" + citation)]
    return dict(
        type="bullet",
        label="대표 논문",
        text=reference.rstrip(". ") + citation,
        items=items,
    )


def _landscape_chapters(view, landscape, drawings, mark, sid, citations, method):
    # The scope quotes the attached list's own definition, which can end in '~니다'.
    # The centre format takes one nominal statement per line, like every other block.
    scope = _sentences(landscape.get("scope", ""))
    if not scope:
        raise OutputError("구조화된 연구 범위를 확인할 수 없습니다.")
    groups = landscape.get("sections", [])
    columns = [clean(column) for column in view.get("columns", []) if clean(column)]
    if not columns:
        columns = ["연구 흐름", "논문 수와 비중", "세부 방법" if method else "세부 과제", "설명"]
    flow_column = columns.index("연구 흐름") if "연구 흐름" in columns else 0
    rows = view.get("rows", []) if isinstance(view.get("rows"), list) else []
    rows_by_name = {}
    table_rows = []
    row_refs = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        cells = row.get("cells", []) if isinstance(row.get("cells"), list) else []
        padded = cells[:len(columns)] + ["미확인"] * max(0, len(columns) - len(cells))
        table_rows.append([_landscape_cell(value) for value in padded])
        name = clean(cells[flow_column]) if flow_column < len(cells) else ""
        if name:
            rows_by_name[name] = row
        row_refs.extend(row.get("refs", []) if isinstance(row.get("refs"), list) else [])

    global_ref = "G1" if "G1" in sid else next(iter(sid), None)
    all_refs = [ref for group in groups for ref in group.get("all_refs", [])]
    source_refs = _valid_refs([*all_refs, *row_refs, global_ref], sid)
    if not source_refs:
        raise OutputError("연구 흐름 표를 뒷받침하는 인용 자료가 없습니다.")
    table = dict(
        type="table",
        columns=columns,
        rows=table_rows,
        source="연구 흐름별 선정 자료 종합" + mark(source_refs),
    )
    scope_citation = mark([global_ref])
    scope_block = dict(
        type="bullet", label="검토 범위", text=scope[0] + scope_citation,
        items=[dict(kind="dash", label="", text=sentence + scope_citation) for sentence in scope[1:]],
    )
    family_bullets = []
    for index, group in enumerate(groups):
        if not isinstance(group, dict):
            continue
        flow = clean(group.get("title", ""))
        row = rows_by_name.get(flow)
        if row is None and index < len(rows):
            row = rows[index]
        family_bullets.append(_landscape_family_bullet(
            group, row or {}, flow_column, mark, sid, global_ref,
        ))
    if not family_bullets:
        family_bullets.append(dict(
            type="bullet", label="분류 정보", text="근거가 있는 연구 흐름 정보 미확인" + mark([global_ref]), items=[],
        ))

    overview = dict(
        title="연구 흐름",
        blocks=[],
        subsections=[
            dict(title="범위와 분포", blocks=[scope_block, *drawings, table]),
            dict(title="주요 방법 계열", blocks=family_bullets),
        ],
    )
    detail_subsections = []
    for group in groups:
        if not isinstance(group, dict):
            continue
        title = clean(group.get("title", ""))
        if not title:
            continue
        outline = group.get("outline") if isinstance(group.get("outline"), dict) else {}
        blocks = [
            block
            for key, label in LANDSCAPE_OUTLINE
            if (block := _landscape_outline_bullet(label, outline.get(key, []), mark, sid))
        ]
        blocks.append(_representative_block(group, citations, mark, sid))
        detail_subsections.append(dict(title=title, blocks=blocks))

    details = dict(title="방법론별 상세", blocks=[], subsections=detail_subsections)
    return [overview, details]


def _general_chapters(view, entries, blocks, drawings, comparison):
    sections = [dict(title=view["title"], blocks=blocks[:2], subsections=[])]
    rest = entries[:]
    if rest[-1]["label"] == "검색 범위":
        intro = [rest.pop()]
        subtitle = "선별 기준과 발표 흐름"
    else:
        intro = rest[:2]
        rest = rest[2:]
        subtitle = "주요 내용과 연결 관계"
    sections[0]["subsections"].append(
        dict(title=subtitle, blocks=[intro[0], *drawings, *blocks[2:], *intro[1:]])
    )
    if len(rest) >= 8 and not comparison:
        sections.append(dict(title="세부 분석", blocks=[rest.pop(0)], subsections=[]))
    size = max(4, (len(rest) + 2) // 3)
    for i in range(0, len(rest), size):
        group = rest[i : i + size]
        subtitle = group[0]["text"].split(" · ")[0]
        if " · " not in group[0]["text"] or not 6 <= len(subtitle) <= 36 or subtitle.startswith("'"):
            subtitle = (
                "연구 결과와 한계"
                if i + size >= len(rest)
                else "후속 연구와 검증"
                if i
                else "주요 연구의 접근법"
            )
        sections[-1]["subsections"].append(dict(title=subtitle, blocks=group))
    last = sections[-1]
    (last["subsections"][-1] if last["subsections"] else last)["blocks"].append(
        dict(type="box", label="한계", text="분석 대상에 포함되지 않은 연구로의 일반화는 유보")
    )
    return sections


def _frame_png(content, *, formats=("PNG", "JPEG", "WEBP")):
    from PIL import Image, ImageOps

    if not isinstance(content, bytes) or not 0 < len(content) <= 20 * 1024 * 1024:
        raise ValueError
    with Image.open(io.BytesIO(content), formats=list(formats)) as image:
        if image.format not in formats or image.width * image.height > 8_000_000 or max(image.size) > 4096:
            raise ValueError
        framed = ImageOps.exif_transpose(image).convert("RGBA")
        framed = ImageOps.contain(
            framed, REPORT_IMAGE_SIZE, method=getattr(Image, "Resampling", Image).LANCZOS,
        )
        canvas = Image.new("RGBA", REPORT_IMAGE_SIZE, (255, 255, 255, 255))
        canvas.alpha_composite(
            framed,
            ((REPORT_IMAGE_SIZE[0] - framed.width) // 2,
             (REPORT_IMAGE_SIZE[1] - framed.height) // 2),
        )
        out = io.BytesIO()
        canvas.save(out, "PNG")
        return out.getvalue()


def decode_png(value):
    if not isinstance(value, str) or len(value) > 7_500_000:
        raise ValueError
    content = base64.b64decode(value, validate=True)
    return _frame_png(content, formats=("PNG",))


def _insert_flow_illustrations(work, sections, themes, citations, sid, papers_root, seen):
    by_source = {sid[c["id"]]: c for c in citations if c["kind"] == "paper"}
    figure_number = 0
    for section in sections:
        if section.get("title") != "방법론별 상세":
            continue
        for subsection in section.get("subsections", []):
            theme = themes.get(subsection.get("title"))
            if not theme or any(block.get("type") == "image" for block in subsection["blocks"]):
                continue
            allowed = set(theme.get("all_refs") or theme.get("refs", []))
            anchors, passages = {}, []
            for index, block in enumerate(subsection["blocks"]):
                if block.get("type") != "bullet":
                    continue
                texts = [block.get("text", ""), *(item.get("text", "") for item in block.get("items", []))]
                body = " ".join(texts)
                passages.append(re.sub(r"\[S\d+(?:,S\d+)*\]", "", body))
                keys = list(dict.fromkeys(
                    key for text in texts
                    for match in re.finditer(r"\[(S\d+(?:,S\d+)*)\]", text)
                    for key in match[1].split(",")
                    if key in by_source and by_source[key]["id"] in allowed
                ))
                for key in keys:
                    priority = (by_source[key]["id"] != theme.get("representative"), len(keys))
                    current = anchors.get(key)
                    if current is None or priority < current[0]:
                        anchors[key] = (priority, subsection["blocks"], index)
            if not anchors:
                continue
            chosen = review_figures.section_figure(
                papers_root,
                [by_source[key] for key in anchors],
                subsection["title"],
                " ".join(passages),
                theme.get("representative"),
                seen,
            )
            if not chosen:
                continue
            key, caption, content, _, _ = chosen
            source = sid[key]
            _, blocks, index = anchors[source]
            figure_number += 1
            path = f"figures/paper-flow-{figure_number}.png"
            (work / "figures").mkdir(exist_ok=True)
            (work / path).write_bytes(_frame_png(content))
            caption = clean(CITE.sub("", caption))
            fig = re.match(r"(?i)^(?:fig(?:ure)?\.?|그림)\s*(\d+[a-z]?)(?:\s*[:.·-]\s*|\s+|$)", caption)
            credit = "원 논문" + (" 그림 " + fig[1] if fig else "")
            if fig:
                caption = caption[fig.end():].strip()
            if not caption or len(caption) > 240 or caption == "논문 그림":
                caption = subsection["title"] + " 관련 도판"
            illustration = dict(
                type="image", path=path, caption=caption, generated=False,
                width=REPORT_IMAGE_SIZE[0], height=REPORT_IMAGE_SIZE[1],
                source=f"{credit} [{source}]",
            )
            blocks.insert(index + 1, illustration)


def _illustrate_sections(work, sections, landscape, citations, sid, papers_root):
    """Place a sourced illustration beside the discussion, once per numbered chapter."""
    seen = set()
    if landscape:
        themes = {s["title"]: s for s in landscape.get("sections", [])}
        _insert_flow_illustrations(work, sections, themes, citations, sid, papers_root, seen)
        return
    by_source = {sid[c["id"]]: c for c in citations if c["kind"] == "paper"}
    for number, section in enumerate(sections, 1):
        groups = [section["blocks"], *(sub["blocks"] for sub in section["subsections"])]
        if any(block["type"] == "image" for blocks in groups for block in blocks):
            continue
        anchors, text = {}, []
        for blocks in groups:
            for i, block in enumerate(blocks):
                if block["type"] != "bullet" or block["label"] == "분류 자료":
                    continue
                line = block["text"]
                ids = re.search(r"\[(S\d+(?:,S\d+)*)\]$", line)
                if not ids:
                    continue
                text.append(line[:ids.start()])
                text.extend(item["text"] for item in block["items"])
                keys = ids[1].split(",")
                for key in keys:
                    if key not in by_source:
                        continue
                    # Prefer a dedicated paper paragraph to a chapter-wide introduction.
                    specific = block["label"] in {"연구 사례", "대표 논문"}
                    current = anchors.get(key)
                    if (current is None or len(keys) < current[0]
                            or (len(keys) == current[0] and specific and not current[1])):
                        anchors[key] = (len(keys), specific, blocks, i)
        if not anchors:
            continue
        chosen = review_figures.section_figure(
            papers_root, [by_source[k] for k in anchors], section["title"], " ".join(text),
            None, seen,
        )
        if not chosen:
            continue
        key, caption, content, _, _ = chosen
        source = sid[key]
        _, _, blocks, index = anchors[source]
        path = f"figures/paper-{number}.png"
        (work/"figures").mkdir(exist_ok=True)
        (work/path).write_bytes(_frame_png(content))
        caption = clean(CITE.sub("",caption))
        fig = re.match(r"(?i)^(?:fig(?:ure)?\.?|그림)\s*(\d+[a-z]?)(?:\s*[:.·-]\s*|\s+|$)", caption)
        credit = "원 논문" + (" 그림 " + fig[1] if fig else "")
        if fig:
            caption = caption[fig.end():].strip()
        if not caption or len(caption)>240 or caption=="논문 그림":
            caption = section["title"] + " 관련 도판"
        illustration = dict(type="image",path=path,caption=caption,generated=False,
                            width=REPORT_IMAGE_SIZE[0],height=REPORT_IMAGE_SIZE[1],
                            source=f"{credit} [{source}]")
        blocks.insert(index+1, illustration)


def prepare(work, question, result, images, *, papers_root=None):
    view, citations = result["presentation"], result["citations"]
    # The server's verification counts describe editing decisions, not research findings.
    # Keep them outside the cited content and the numerical evidence passed to the builder.
    raw_notice = view.get("verification_notice")
    if isinstance(raw_notice, str):
        raw_notice = re.sub(r"(작성|검증|제외)했습니다(?=[.(]|$)", r"\1", raw_notice)
    notice = " · ".join(_sentences(raw_notice))
    scope_note = dict(label="검증 범위", text=notice) if notice else None
    today = date.today().isoformat()
    sid = {c["id"]: "S" + str(i) for i, c in enumerate(citations, 1)}
    sources, facts = {}, []
    for item in citations:
        key = sid[item["id"]]
        bib = item.get("bibliography") or {}
        title = clean(bib.get("text") or item["label"]) if item["kind"] in {"paper", "file"} else "자체 집계"
        sources[key] = dict(
            kind="file",
            ref=key,
            tier="B",
            publisher="",
            title=title,
            date="",
            url=paper_refs.public_url(bib.get("url")),
            retrieved=today,
            same_as="",
        )
        excerpt = clean(item.get("excerpt", ""))
        # Never use the model's own assertions to mark its numbers verified.
        for start in range(0, max(1, len(excerpt)), 200):
            facts.append(
                dict(
                    label="근거",
                    claim=clean(item["label"]),
                    evidence=excerpt[start : start + 200],
                    sources=[key],
                    date=item.get("date", ""),
                    subsection="",
                )
            )

    def mark(ids):
        ids = list(dict.fromkeys(sid[k] for k in ids if k in sid))
        if not ids:
            raise OutputError("인용 근거가 없는 문단은 한글 보고서로 변환할 수 없습니다.")
        return " [" + ",".join(ids) + "]"

    entries, highlights = [], []
    comparison = result.get("context", {}).get("retrieval") == "paper-comparison"
    landscape = view.get("landscape")
    analysis = view.get("insights", {})
    if landscape:
        for group in landscape.get("sections", []):
            outline = group.get("outline") if isinstance(group.get("outline"), dict) else {}
            for key in ("overview", "result"):
                statements = outline.get(key, [])
                if not isinstance(statements, list):
                    continue
                supported = next((
                    text[0]
                    for item in statements
                    if isinstance(item, dict) and _valid_refs(item.get("refs", []), sid)
                    if (text := _sentences(item.get("text", "")))
                ), None)
                if supported:
                    highlights.append(supported)
    else:
        body = result["answer"].removesuffix(analysis.get("ending", "")).rstrip()
        for part in re.split(r"(?<=\])\n\n", body):
            if not part.strip():
                continue
            ids = CITE.findall(part)
            ref = mark(ids)
            part = CITE.sub("", part).strip()
            heading = re.match(r"^\*\*(.+?)\*\*\s*", part)
            title = clean(heading[1]) if heading else ""
            text = part[heading.end() :] if heading else part
            sentences = [nominal(s) for s in answer_text.sentences(text)]
            if not sentences:
                sentences = [nominal(title)]
            if title not in ("검색 범위", "지식그래프에서 확인한 관계"):
                # The comparison schema puts the joint conclusion after each side's evidence.
                # A short follow-up can depend on a subject introduced in the previous sentence.
                highlights.append(sentences[-1] if comparison else sentences[0])
            for j in range(0, len(sentences), 4):
                label = "세부 내용" if j else (title or "주요 내용")
                if len(label) > 8:
                    sentences[j] = nominal(label) + " · " + sentences[j]
                    label = "연구 결과"
                items = [dict(kind="dash", label="", text=s + ref) for s in sentences[j + 1 : j + 4]]
                entries.append(dict(type="bullet", label=label, text=sentences[j] + ref, items=items))
    if not entries and not landscape:
        raise OutputError("저장할 답변이 없습니다.")
    summary = [dict(label="핵심", text=(highlights or ["연구 결과 종합"])[0])]
    if len(highlights) > 1:
        summary.append(dict(label="주요 결과", text=highlights[-1]))
    papers = sum(c["kind"] == "paper" for c in citations)
    files = sum(c["kind"] == "file" for c in citations)
    summary += [
        dict(
            label="자료 범위",
            text=(f"본문에 인용한 연구 논문 {papers}편 · 첨부파일 {files}개" if files else
                  f"본문에 인용한 연구 논문 {papers}편" if papers else "분석 대상 자료 자체 집계"),
        ),
        scope_note or dict(label="검토", text="선정한 연구 범위 내 결과로 해석 필요"),
    ]
    if landscape:
        overview_refs = ["G1" if "G1" in sid else next(iter(sid), None)]
        overview_refs = [ref for ref in overview_refs if ref]
    else:
        overview_refs = [c["id"] for c in citations if c["kind"] != "paper"] or CITE.findall(result["answer"])[:1]
    method = result.get("context", {}).get("axis") == "method"
    blocks = [] if landscape else [dict(
        type="bullet", label="검토 범위",
        text=("인용 근거를 확인한 내용에 한정" if notice else "선정한 연구의 방법과 결과에 근거한 분석")
        + mark(overview_refs), items=[],
    )]
    if not landscape:
        stride = 5
        for start in range(0, len(view["rows"]), stride):
            rows = view["rows"][start : start + stride]
            cells = [table_row(row["cells"]) for row in rows]
            columns = [clean(s) for s in view["columns"]]
            refs = (key for row in rows for key in row["refs"])
            blocks.append(dict(type="table", columns=columns, rows=cells,
                               source="선정 자료 종합" + mark(refs)))
    drawings = []
    for i, image in enumerate(images):
        path = f"figures/view-{i}.png"
        (work / "figures").mkdir(exist_ok=True)
        (work / path).write_bytes(decode_png(image["png"]))
        if image["kind"] == "online":
            caption, ids = image["provider"] + " 설명 그림", sid
        else:
            fig = view["figures"][image["index"]]
            caption = fig["title"]
            if fig["kind"]=="mindmap" and all(n["count"]<=12 for n in fig["nodes"]):
                caption += " (점마다 논문 한 편, 금색은 대표 논문)"
            ids = (
                overview_refs
                if fig.get("nodes")
                else (key for part in fig.get("events", fig.get("edges", [])) for key in part["refs"])
            )
        drawings.append(
            dict(
                type="image",
                path=path,
                caption=caption,
                generated=image["kind"] == "online",
                width=REPORT_IMAGE_SIZE[0],
                height=REPORT_IMAGE_SIZE[1],
                source="분석 결과 재구성" + mark(ids),
            )
        )
    if landscape:
        groups = landscape.get("sections", [])
        sections = _landscape_chapters(view, landscape, drawings, mark, sid, citations, method)
        classified = papers if notice else result.get("context", {}).get("matched_count", papers)
        classification = dict(
            label="주요 결과",
            text=("주된 방법론" if method else "과학 과제")
            + f"에 따라 논문 {classified}편을 "
            + f"{len(groups)}개 흐름으로 분류",
        )
        if len(highlights) > 1 and len(summary) > 1:
            summary[1] = classification
        else:
            summary.insert(1, classification)
        global_highlights = [
            (clean(item.get("label", "")) if isinstance(item.get("label", ""), str) else "",
             CITE.sub("", item.get("summary", "")))
            for item in analysis.get("items", [])
            if isinstance(item, dict) and _valid_refs(item.get("refs", []), sid)
            and isinstance(item.get("summary", ""), str) and clean(item.get("summary", ""))
        ]
        if not global_highlights:
            conclusion = landscape.get("conclusion", "")
            if isinstance(conclusion, str) and _valid_refs(CITE.findall(conclusion), sid):
                body = re.sub(r"^\s*\*\*.*?\*\*\s*", "", conclusion)
                statements = _sentences(body)
                if statements:
                    global_highlights.append(("접점", statements[0]))
        if global_highlights and len(summary) < 5:
            label, text = global_highlights[0]
            label = label if 2 <= len(label) <= 6 else "시사점"
            summary.append(dict(label=label, text=nominal(text)))
    elif result.get("context", {}).get("survey_supplement_only"):
        # The sole verified source is the KG search scope. Do not present it as findings.
        summary[0] = dict(label="제공 내용", text="기관 논문 검색 범위와 보충 참고문헌")
        sections = [dict(title="논문 검색 및 선별 기준", blocks=entries, subsections=[])]
    else:
        sections = _general_chapters(view, entries, blocks, drawings, comparison)
    if analysis.get("items") and not landscape:
        # Both ends of the report come from the same verified interpretation.
        summary = [dict(label=item["label"], text=nominal(item["summary"])) for item in analysis["items"]]
        if len(summary) < 3:
            summary += [
                dict(label="인용 자료", text=f"본문에 인용한 연구 논문 {papers}편"),
                scope_note or dict(label="해석 범위", text="선정 자료의 검증 조건에 한정"),
            ]
        elif scope_note:
            # The summary box takes at most five items. Never displace a verified finding.
            if len(summary) < 5:
                summary.append(scope_note)
            else:
                sections[0]["blocks"].insert(0, dict(type="box", label="한계", text=notice))
        final = []
        for item in analysis["items"]:
            label = "의미와 과제" if item["label"] == "시사점" else item["label"]
            ref = mark(item["refs"])
            points = [nominal(s) + ref for s in answer_text.sentences(item["detail"])]
            final.append(
                dict(
                    type="bullet",
                    label=label,
                    text=points[0],
                    items=[dict(kind="dash", label="", text=s) for s in points[1:]],
                )
            )
        last = sections[-1]
        # The center template provides ten numbered chapters, including the overview.
        if len(sections) < 10:
            sections.append(
                dict(
                    title="시사점",
                    blocks=final[:1],
                    subsections=[dict(title="연구 결과의 해석과 과제", blocks=final[1:])]
                    if len(final) > 1
                    else [],
                )
            )
        else:
            last["subsections"].append(dict(title="시사점", blocks=final))
    _illustrate_sections(work, sections, landscape, citations, sid,
                         Path(papers_root or ROOT/"docs"/"papers").resolve())
    draft = dict(
        title=clean(answer_title.for_result(question, result)),
        date=today,
        summary=summary,
        sections=sections,
    )
    for file, content in (
        ("draft", draft),
        ("sources", sources),
        ("brief/meta", {"depth": "quick"}),
        ("findings", [dict(findings=facts, tables=[], gaps=[]) for _ in sections]),
    ):
        path = work / (file + ".json")
        path.parent.mkdir(exist_ok=True)
        if file == "draft":
            content = _strip_links(content)
        path.write_text(json.dumps(content, ensure_ascii=False), encoding="utf-8")


def _strip_links(value):
    if isinstance(value, str):
        text = re.sub(r"[@#]ai4s-neurips(\d{4})", r"NeurIPS \1 관련 AI for Science", LINK.sub("", value),flags=re.I)
        return text.replace("토픽 수록과 학회 채택 여부는 별개","수집 자료 중 학회 채택 여부는 별도 확인 필요")
    if isinstance(value, list):
        return [_strip_links(v) for v in value]
    if isinstance(value, dict):
        return {k: _strip_links(v) for k, v in value.items()}
    return value


def _keep_study_figures(doc, header):
    """Keep a representative study's lead, illustration and key finding together in Hancom."""
    from copy import deepcopy

    styles = header.find(".//{*}paraProperties")
    originals = {p.get("id"): p for p in styles}
    linked = {}

    def keep(p):
        key = p.get("paraPrIDRef")
        if key not in originals:
            return
        if key not in linked:
            style = deepcopy(originals[key])
            style.set("id", str(len(styles)))
            setting = style.find("{*}breakSetting")
            setting.set("keepWithNext", "1")
            setting.set("keepLines", "1")
            styles.append(style)
            linked[key] = style.get("id")
        p.set("paraPrIDRef", linked[key])

    paragraphs = list(doc)

    def text(i):
        return "".join(paragraphs[i].itertext()).strip()

    for i, p in enumerate(paragraphs):
        if p.find(".//{*}pic") is None or i < 2 or i+2 >= len(paragraphs):
            continue
        # The policy template already links picture → caption → credit. Extend
        # that chain over the adjacent spacing paragraphs for this block only.
        if "원 논문" not in text(i+2):
            continue
        # Walk back over the representative's dash items to its lead line.
        start = None
        for j in range(i - 1, max(-1, i - 12), -1):
            line = text(j)
            if "대표 논문" in line and line[:1] in "ㅇ☞":
                start = j
                break
            if line and not line.startswith("-"):
                break
        if start is None:
            continue
        for node in paragraphs[start:i]:
            keep(node)
        if i+4 < len(paragraphs) and "(주요 결과)" in text(i+4):
            end = i+4
            if i+6 < len(paragraphs) and not text(i+5) and text(i+6).startswith("-"):
                end = i+6
            for node in paragraphs[i+2:end]:
                keep(node)
    styles.set("itemCnt", str(len(styles)))


def _survey_appendix(doc, citations, supplement, additional):
    """Append server-selected review text, never model prose or numbered evidence."""
    from lxml import etree

    def plain(value):
        return CITE.sub("", clean(value)).strip() if isinstance(value, str) else ""

    cited = {c["id"] for c in citations}
    seen = {c["node_id"] for c in citations if c.get("node_id")}

    def papers(items):
        for item in items:
            key = item.get("node_id")
            if key and key not in seen and item.get("id") not in cited and plain(item.get("label")):
                seen.add(key)
                yield item

    selected = list(papers(p for p in supplement if p.get("kind") == "paper"))
    extra = list(papers(additional))
    if not selected and not extra:
        return []

    hp = "{http://www.hancom.co.kr/hwpml/2011/paragraph}"
    ids = {e.get("id") for e in doc.iter()}
    preview = []
    next_id = 1000000001

    def add(text, para=30, char=18):
        # Use the policy template's subheading, reference, note and spacer styles.
        nonlocal next_id
        while str(next_id) in ids:
            next_id += 1
        p = etree.SubElement(doc, hp + "p", id=str(next_id), paraPrIDRef=str(para),
                             styleIDRef="0", pageBreak="0" if preview else "1", columnBreak="0", merged="0")
        next_id += 1
        run = etree.SubElement(p, hp + "run", charPrIDRef=str(char))
        etree.SubElement(run, hp + "t").text = text or None
        preview.append(text)

    if selected:
        add(f"보충 참고문헌 · {len(selected)}편", 35, 14)
        note = "※ 본문에 인용하지 않은 선별 논문입니다."
        if any(p.get("sections") for p in selected):
            note += " Paper Curation 리뷰 발췌 옆의 행 번호는 해당 리뷰의 원문 위치를 나타냅니다."
        add(note, 24, 34)
        for paper in selected:
            add("", 18, 19)
            bib = paper.get("bibliography") or {}
            add("• " + (plain(bib.get("text")) or plain(paper["label"])), 35, 9)
            reason = ("모델 문단이 인용 검증을 통과하지 못해 본문에서 제외"
                      if paper.get("reason") == "validation" else "본문 미인용")
            affiliations = ", ".join(filter(None, map(plain, paper.get("affiliations") or [])))
            url = paper_refs.public_url(bib.get("url")) or paper_refs.public_url(paper.get("url"))
            excerpts = []
            for section in paper.get("sections") or []:
                text, line = section.get("text"), section.get("line")
                # Never rewrite a quotation to remove a link, a marker or a control.
                if not review_passages.safe_excerpt(text):
                    continue
                where = f" · {line}행" if type(line) is int and line > 0 else ""
                excerpts.append(f"({plain(section.get('label')) or '리뷰 발췌'}{where}) {text}")
            metadata = (reason, "" if excerpts else "서지정보만 수록", "서지 소속 " + affiliations if affiliations else "", url)
            add(" · ".join(filter(None, metadata)), 24, 34)
            for excerpt in excerpts:
                add(excerpt)
    if extra:
        if selected:
            add("", 18, 19)
        add(f"검색된 추가 논문 · {len(extra)}편", 35, 14)
        add("※ 검색 결과 중 본문 인용 및 리뷰 발췌 대상에서 제외된 논문입니다.", 24, 34)
        for paper in extra:
            add("• " + plain(paper["label"]))
    return preview


def _numbered_package(target, refs, citations, *, landscape=False, supplement=(), additional=()):
    """Retain the validated body and its numbering before any uncited appendix."""
    from lxml import etree

    mapping = {}
    for ref in refs:
        item = citations[int(ref["source_id"][1:]) - 1]
        if item["kind"] in {"paper", "file"}:
            mapping[ref["n"]] = len(mapping) + 1
        if ref["url"] and paper_refs.public_url(ref["url"]) != ref["url"]:
            raise OutputError("외부 공개용 참고문헌의 주소를 확인할 수 없습니다.")

    def label(match):
        numbers = []
        for part in match[1].split(","):
            ends = list(map(int, part.split("~")))
            if not 1 <= ends[0] <= ends[-1] <= len(refs):
                return match[0]
            numbers.extend(mapping[i] for i in range(ends[0], ends[-1] + 1) if i in mapping)
        if not numbers:
            return " (자체 집계)"
        chunks = []
        for n in numbers:
            if chunks and chunks[-1][-1] + 1 == n:
                chunks[-1].append(n)
            else:
                chunks.append([n])
        return (
            " ["
            + ", ".join(f"{c[0]}–{c[-1]}" if len(c) > 2 else ", ".join(map(str, c)) for c in chunks)
            + "]"
        )

    def cite(text):
        return re.sub(r" +\[(\d+(?:[~,]\d+)*)\](?=\s*$)", label, text)

    out = io.BytesIO()
    with zipfile.ZipFile(target) as original, zipfile.ZipFile(out, "w") as package:
        doc = etree.fromstring(original.read("Contents/section0.xml"))
        body, appendix, found = True, [], []
        labeled = False
        for para in list(doc):
            spans = list(para.iter("{*}t"))
            if not spans:
                continue
            if "".join(s.text or "" for s in spans).strip() == "붙임 참고자료(출처)":
                body = False
                appendix.append(para)
                for span in spans:
                    if span.text:
                        span.text = span.text.replace("참고자료(출처)", "참고문헌")
            if body:
                for span in spans:
                    if span.text:
                        span.text = cite(span.text)
                        if landscape and para.get("paraPrIDRef") == "102":
                            span.text = re.sub(r"^\s*\*\s*(?:※\s*)?", "   ※ ", span.text)
                        if span.text.endswith(" (자체 집계)"):
                            if labeled and not span.text.startswith("※"):
                                span.text = span.text.removesuffix(" (자체 집계)")
                            labeled = True
                continue
            number = re.fullmatch(r"\s*(\d+)\.\s*", spans[0].text or "")
            if not number:
                continue
            n = int(number[1])
            found.append(n)
            if n not in mapping:
                following = para.getnext()
                doc.remove(para)
                if following is not None and not "".join(following.itertext()).strip():
                    doc.remove(following)
                continue
            spans[0].text = f"[{mapping[n]}] "
            spans[1].text = refs[n - 1]["text"]
        if found != [r["n"] for r in refs]:
            raise OutputError("한글 문서의 본문 인용과 참고문헌을 대조할 수 없습니다.")
        if not mapping:
            for paragraph in appendix:
                doc.remove(paragraph)
        header = etree.fromstring(original.read("Contents/header.xml"))
        _keep_study_figures(doc, header)
        preview = original.read("Preview/PrvText.txt").decode("utf-8").split("붙임  참고자료(출처)")[0]
        preview_lines = []
        for line in preview.splitlines():
            line = cite(line)
            if landscape:
                line = re.sub(r"^\s*\*\s*(?:※\s*)?", "   ※ ", line)
            if not line.startswith("※") and any("자체 집계" in old for old in preview_lines):
                line = line.removesuffix(" (자체 집계)")
            preview_lines.append(line)
        preview = "\r\n".join(preview_lines)
        if mapping:
            preview += "\r\n붙임  참고문헌\r\n" + "\r\n".join(
                f"[{mapping[r['n']]}] {r['text']} {r['url']}" for r in refs if r["n"] in mapping
            )
        if supplement or additional:
            preview = "\r\n".join([preview, *_survey_appendix(doc, citations, supplement, additional)])
        for entry in original.infolist():
            data = original.read(entry)
            if entry.filename == "Contents/section0.xml":
                data = etree.tostring(doc, xml_declaration=True, encoding="UTF-8", standalone=True)
            elif entry.filename == "Contents/header.xml":
                data = etree.tostring(header, xml_declaration=True, encoding="UTF-8", standalone=True)
            elif entry.filename == "Contents/content.hpf" and "version.xml" in original.namelist():
                package_info = etree.fromstring(data)
                manifest = package_info.find("{*}manifest")
                if manifest is not None and not any(item.get("href") == "version.xml" for item in manifest):
                    etree.SubElement(manifest, manifest[0].tag, {"id": "version", "href": "version.xml",
                                                                "media-type": "application/xml"})
                    data = etree.tostring(package_info, xml_declaration=True, encoding="UTF-8", standalone=True)
            elif entry.filename == "Preview/PrvText.txt":
                data = (preview[:1000].rsplit("\r\n", 1)[0] if len(preview)>1000 else preview).encode("utf-8")
            if entry.filename.endswith((".xml", ".hpf", ".txt", ".rdf")):
                if re.search(
                    rb"(?i)(?:localhost|127\.0\.0\.1|zotero:|file://|/Users/|/papers/[^/]+/index\.html)", data
                ):
                    raise OutputError("내부 주소가 남아 있어 외부용 문서 저장을 중지했습니다.")
            package.writestr(entry, data)
    return out.getvalue()


def _build_failure(work):
    """Name the centre-format rules that failed and where, never the report text itself."""
    try:
        lines = (work / "out" / "lint.txt").read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeError):
        lines = []
    start = next((i for i, line in enumerate(lines) if re.fullmatch(r"오류 \d+건", line)), None)
    errors = []
    for line in lines[start + 1:] if start is not None else ():
        if not line.strip():
            break
        errors.append(line.split(" :: ", 1)[0])
    if not errors:
        return "한글 보고서 양식 또는 인용 검사를 통과하지 못했습니다. HTML로 저장할 수 있습니다."
    shown = "; ".join(errors[:2]) + (f" 외 {len(errors) - 2}건" if len(errors) > 2 else "")
    return f"한글 보고서 양식 검사를 통과하지 못했습니다({shown}). HTML로 저장할 수 있습니다."


def render(question, result, images, *, papers_root=None):
    if not (BUILD.is_file() and PYTHON.is_file()):
        raise OutputError(
            "ai4s-policy-report 스킬과 AI4S 실행 환경이 필요합니다. HTML 저장은 사용할 수 있습니다."
        )
    with tempfile.TemporaryDirectory(prefix="kg-answer-") as tmp:
        work = Path(tmp)
        prepare(work, question, result, images, papers_root=papers_root)
        target = work / "answer.hwpx"
        env = {
            **os.environ,
            "AI4S_ROOT": str(AI4S),
            "PATH": str(Path.home() / ".local/bin") + os.pathsep + os.environ.get("PATH", ""),
        }
        proc = subprocess.run(
            [str(PYTHON), str(BUILD), str(work), "--out", str(target)],
            cwd=work,
            env=env,
            capture_output=True,
            timeout=90,
        )
        if proc.returncode or not target.is_file() or not zipfile.is_zipfile(target):
            raise OutputError(_build_failure(work))
        with zipfile.ZipFile(target) as package:
            if package.testzip() or "Contents/section0.xml" not in package.namelist():
                raise OutputError("한글 파일의 문서 구조를 확인하지 못했습니다.")
        review = json.loads((work / "out/review.json").read_text())
        refs = json.loads((work / "out/report.json").read_text())["references"]
        return _numbered_package(
            target,
            refs,
            result["citations"],
            landscape=bool(result["presentation"].get("landscape")),
            supplement=result["presentation"].get("survey_supplement") or (),
            additional=result.get("context", {}).get("additional_papers") or (),
        ), len(review["items"])
