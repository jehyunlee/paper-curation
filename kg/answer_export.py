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
    from . import answer_text, paper_refs
else:
    import answer_text
    import paper_refs

ROOT = Path(__file__).resolve().parents[1]
AI4S = Path(os.environ.get("AI4S_ROOT", ROOT.parent / "ai4s")).expanduser()
PYTHON = AI4S / ".venv/bin/python"
SKILL = Path(
    os.environ.get("AI4S_POLICY_REPORT_DIR", Path.home() / ".gjc/agent/skills/ai4s-policy-report")
).expanduser()
BUILD = SKILL / "scripts/build_report.py"
CITE = re.compile(r"\[(G\d+)\]")
LINK = re.compile(r"""(?ix)(?:(?:[a-z][\w+.-]*://|(?:file|zotero|obsidian|javascript|data|mailto):|www\.)
                 |(?:localhost|127\.\d+\.\d+\.\d+|\[::1\])\b
                 |(?:/|\\)(?:papers|Users|home|private|Volumes|tmp|docs|kg|\.cache|AppData)(?:/|\\)
                 |(?:\.\.?/|~/|[a-z]:\\)) [^\s<>"']*""")


class OutputError(Exception):
    """A user-safe explanation. Never return raw engine logs."""


def clean(text):
    text = re.sub(r"[\x00-\x08\x0b-\x1f\ud800-\udfff\ufffe\uffff]", "", str(text))
    text = LINK.sub("", text)
    return " ".join(re.sub(r"\[S\d+[^\]]*\]", "", text.replace("**", "")).split())


def nominal(text):
    text = answer_text.nominal(clean(text))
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
        clean(cells[0]) or "미확인",
        *[nominal(parts[0]) if (parts := answer_text.sentences(value)) else "미확인" for value in cells[1:]],
    ]


def decode_png(value):
    from PIL import Image

    if not isinstance(value, str) or len(value) > 7_500_000:
        raise ValueError
    content = base64.b64decode(value, validate=True)
    with Image.open(io.BytesIO(content), formats=["PNG"]) as pic:
        if pic.width * pic.height > 8_000_000 or max(pic.size) > 4096:
            raise ValueError
        out = io.BytesIO()
        pic.convert("RGBA").save(out, "PNG")
        return out.getvalue()


def prepare(work, question, result, images):
    view, citations = result["presentation"], result["citations"]
    today = date.today().isoformat()
    sid = {c["id"]: "S" + str(i) for i, c in enumerate(citations, 1)}
    sources, facts = {}, []
    for item in citations:
        key = sid[item["id"]]
        bib = item.get("bibliography") or {}
        title = clean(bib.get("text") or item["label"]) if item["kind"] == "paper" else "자체 집계"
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
    themes = {s["title"] for s in landscape["sections"]} if landscape else set()
    breaks = []
    for part in re.split(r"(?<=\])\n\n", result["answer"]):
        if not part.strip():
            continue
        ids = CITE.findall(part)
        ref = mark(ids)
        part = CITE.sub("", part).strip()
        heading = re.match(r"^\*\*(.+?)\*\*\s*", part)
        title = clean(heading[1]) if heading else ""
        if landscape and (title in themes or title == "흐름 간 접점"):
            breaks.append((len(entries), title))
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
    if not entries:
        raise OutputError("저장할 답변이 없습니다.")
    summary = [dict(label="핵심", text=(highlights or ["연구 결과 종합"])[0])]
    if len(highlights) > 1:
        summary.append(dict(label="주요 결과", text=highlights[-1]))
    papers = sum(c["kind"] == "paper" for c in citations)
    summary += [
        dict(
            label="자료 범위",
            text=f"본문에 인용한 연구 논문 {papers}편" if papers else "분석 대상 자료 자체 집계",
        ),
        dict(label="검토", text="선정한 연구 범위 내 결과로 해석 필요"),
    ]
    question = re.sub(r"(?<!\S)@[\w.-]+\s*", "", clean(question))
    subject = re.sub(
        r"(관계|공통점|차이|현황|동향|전망|특징|결과|의미)[은는]$", r"\1", question.rstrip(" ?？.")
    )
    overview_refs = [c["id"] for c in citations if c["kind"] != "paper"] or CITE.findall(result["answer"])[:1]
    scope_text = (
        "논문 제목과 연구 내용을 기준으로 주된 과제에 따라 한 편씩 분류함"
        if landscape
        else "선정한 연구의 방법과 결과를 근거로 분석함"
    )
    blocks = [dict(type="bullet", label="검토 범위", text=scope_text + mark(overview_refs), items=[])]
    stride = 4 if landscape and len(view["rows"]) == 7 else 5
    for start in range(0, len(view["rows"]), stride):
        rows = view["rows"][start : start + stride]
        cells = [table_row(row["cells"]) for row in rows]
        columns = [clean(s) for s in view["columns"]]
        refs = overview_refs if landscape else (k for row in rows for k in row["refs"])
        blocks.append(dict(type="table", columns=columns, rows=cells, source="선정 자료 종합" + mark(refs)))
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
                source="분석 결과 재구성" + mark(ids),
            )
        )
    sections = [dict(title=view["title"], blocks=blocks[:2], subsections=[])]
    # Keep a chart with the claims that explain it. Never force a page break
    # immediately after a stand-alone picture.
    rest = entries[:]
    if breaks:
        intro = entries[: breaks[0][0]]
        rest = []
        subtitle = "선별 기준과 연구 흐름"
        for i, (start, name) in enumerate(breaks):
            end = breaks[i + 1][0] if i + 1 < len(breaks) else len(entries)
            details = entries[start:end]
            lead = min(2, len(details))
            if len(details) > 1 and details[1]["label"] != "세부 내용":
                lead = 1
            chapter = dict(title=name, blocks=details[:lead], subsections=[])
            # Keep the paragraphs for a single review together across subsection boundaries.
            for block in details[lead:]:
                parts = chapter["subsections"]
                if not parts or (
                    block["label"] != "세부 내용" and len(parts[-1]["blocks"]) >= 3 and len(parts) < 3
                ):
                    parts.append(dict(title=f"대표 연구 분석 {len(parts) + 1}", blocks=[]))
                parts[-1]["blocks"].append(block)
            sections.append(chapter)
        summary[1] = dict(
            label="주요 결과",
            text=f"과학 과제에 따라 논문 {result['context']['matched_count']}편을 {len(themes)}개 흐름으로 분류",
        )
    elif rest[-1]["label"] == "검색 범위":
        intro = [rest.pop()]
        subtitle = "선별 기준과 발표 흐름"
    else:
        intro = rest[:2]
        rest = rest[2:]
        subtitle = "주요 내용과 연결 관계"
    sections[0]["subsections"].append(
        dict(title=subtitle, blocks=[intro[0], *drawings, *blocks[2:], *intro[1:]])
    )
    if breaks and len(intro) > 5:
        head = sections[0]["subsections"][0]
        head["blocks"] = [*intro[:2], *drawings, *blocks[2:]]
        for offset in range(2, len(intro), 4):
            sections[0]["subsections"].append(
                dict(
                    title="핵심 과제와 접근법" if offset == 2 else "분야별 연구 방향",
                    blocks=intro[offset : offset + 4],
                )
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
    if landscape and re.search(r"AI\s*(?:for|4)\s*S(?:cience)?", question, re.I):
        subject = view["title"].replace("연구 흐름", "AI for Science 연구 동향")
    draft = dict(
        title=clean(subject) if 0 < len(subject) <= 48 else view["title"] + " 분석",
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
        return LINK.sub("", value)
    if isinstance(value, list):
        return [_strip_links(v) for v in value]
    if isinstance(value, dict):
        return {k: _strip_links(v) for k, v in value.items()}
    return value


def _numbered_package(target, refs, citations):
    """Keep the skill's editable layout and validation. Format only its citation runs."""
    from lxml import etree

    mapping = {}
    for ref in refs:
        item = citations[int(ref["source_id"][1:]) - 1]
        if item["kind"] == "paper":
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
        preview = original.read("Preview/PrvText.txt").decode("utf-8").split("붙임  참고자료(출처)")[0]
        preview_lines = []
        for line in preview.splitlines():
            line = cite(line)
            if not line.startswith("※") and any("자체 집계" in old for old in preview_lines):
                line = line.removesuffix(" (자체 집계)")
            preview_lines.append(line)
        preview = "\r\n".join(preview_lines)
        if mapping:
            preview += "\r\n붙임  참고문헌\r\n" + "\r\n".join(
                f"[{mapping[r['n']]}] {r['text']} {r['url']}" for r in refs if r["n"] in mapping
            )
        for entry in original.infolist():
            data = original.read(entry)
            if entry.filename == "Contents/section0.xml":
                data = etree.tostring(doc, xml_declaration=True, encoding="UTF-8", standalone=True)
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


def render(question, result, images):
    if not (BUILD.is_file() and PYTHON.is_file()):
        raise OutputError(
            "ai4s-policy-report 스킬과 AI4S 실행 환경이 필요합니다. HTML 저장은 사용할 수 있습니다."
        )
    with tempfile.TemporaryDirectory(prefix="kg-answer-") as tmp:
        work = Path(tmp)
        prepare(work, question, result, images)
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
            raise OutputError(
                "한글 보고서 양식 또는 인용 검사를 통과하지 못했습니다. HTML로 저장할 수 있습니다."
            )
        with zipfile.ZipFile(target) as package:
            if package.testzip() or "Contents/section0.xml" not in package.namelist():
                raise OutputError("한글 파일의 문서 구조를 확인하지 못했습니다.")
        review = json.loads((work / "out/review.json").read_text())
        refs = json.loads((work / "out/report.json").read_text())["references"]
        return _numbered_package(target, refs, result["citations"]), len(review["items"])
