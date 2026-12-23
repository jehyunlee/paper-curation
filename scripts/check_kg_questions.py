"""Replay private questions against the current graph without calling a generation model."""
import argparse
import json
from pathlib import Path
import re
import sys
import time
from urllib.parse import unquote, urlsplit

ROOT = Path(__file__).resolve().parents[1]


def check(case, result, version):
    if result.get("provider") != "kg" or result.get("snapshot_id") != version:
        raise ValueError("unexpected provider or graph revision")
    if result.get("context", {}).get("retrieval") != case["route"]:
        raise ValueError("unexpected retrieval route")
    refs = {r["id"]: r for r in result["citations"]}
    if len(refs) != len(result["citations"]):
        raise ValueError("duplicate citation ID")
    table = result.get("presentation") or {}
    rows = table.get("rows", [])
    visible = "\n".join([result["answer"], *table.get("columns", []), *(str(c) for r in rows for c in r["cells"])])
    if len(rows) < case.get("min_rows", 0):
        raise ValueError("insufficient table rows")
    if any(t not in visible for t in case.get("contains", [])) or any(t in visible for t in case.get("exclude", [])):
        raise ValueError("unexpected answer contents")
    markers = set(re.findall(r"\[(G\d+)\]", visible))
    for row in rows:
        if not row.get("refs") or len(row["cells"]) != len(table["columns"]):
            raise ValueError("invalid evidence table")
        markers.update(row["refs"])
    if not markers or not markers <= refs.keys():
        raise ValueError("missing or unresolved reference")
    papers = []
    for ref in refs.values():
        if not ref.get("excerpt", "").strip():
            raise ValueError("empty reference")
        if ref.get("kind") != "paper":
            continue
        url = urlsplit(ref["url"])
        path = unquote(url.path)
        if url.scheme or url.netloc or not re.fullmatch(r"/papers/[^/]+/index\.html", path):
            raise ValueError("unexpected review link")
        file = (ROOT / "docs" / path.lstrip("/")).resolve()
        if not file.is_relative_to((ROOT / "docs/papers").resolve()) or not file.is_file():
            raise ValueError("missing review HTML")
        if case["route"] in ("paper-recall", "method-examples"):
            if ref["excerpt"] not in file.with_name("review.md").read_text(encoding="utf-8"):
                raise ValueError("non-verbatim review excerpt")
        papers.append(ref["label"])
    if case.get("first") and (not papers or case["first"] not in papers[0]):
        raise ValueError("wrong first paper")
    return len(rows), len(papers)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cases", type=Path, help="Local JSON list with id, question and expected route")
    parser.add_argument("--repeat", type=int, choices=range(1, 11), default=1)
    args = parser.parse_args()
    try:
        cases = json.loads(args.cases.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    if not isinstance(cases, list) or not cases:
        parser.error("a non-empty question list is required")
    for n, case in enumerate(cases, 1):
        if (not isinstance(case, dict)
                or any(not isinstance(case.get(k), str) or not case[k].strip() for k in ("id", "route", "question"))
                or not isinstance(case.get("first", ""), str)
                or type(case.get("min_rows", 0)) is not int or case.get("min_rows", 0) < 0
                or any(not isinstance(case.get(k, []), list) or any(not isinstance(t, str) for t in case[k])
                       for k in ("contains", "exclude") if k in case)):
            parser.error(f"invalid question at position {n}")
    sys.path.insert(0, str(ROOT))
    from kg.chat import ChatService, ChatError
    root = ROOT / "kg"
    version = json.loads((root / "current.json").read_bytes())["snapshot_id"]
    service = ChatService(root, ROOT / "docs/papers")
    scope = dict(mode="overview", snapshot_id=version)
    service.corpus._view(scope)
    failures = 0
    print(f"snapshot {version} · KG only · timings exclude graph initialization")
    for attempt in range(1, args.repeat + 1):
        for case in cases:
            start = time.monotonic()
            try:
                result = service.plan(dict(question=case["question"], provider="kg", scope=scope), inline_graph=True)
                rows, papers = check(case, result, version)
                status = f"OK  {rows} rows, {papers} papers"
            except (ChatError, ValueError, KeyError, OSError) as exc:
                status = f"FAIL {exc}"
                failures += 1
            print(f"{attempt} {case['id']} {case['route']} {time.monotonic()-start:.3f}s {status}", flush=True)
    return int(failures > 0)


if __name__ == "__main__":
    sys.exit(main())
