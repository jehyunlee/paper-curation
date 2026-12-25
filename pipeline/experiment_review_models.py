#!/usr/bin/env python3
"""Compare review-generation models on the same papers: quality and cost.

Each arm runs the production ``run_update_force.write_review`` path (same
prompt, same ``emit_review`` schema, same Data Artifacts call) into a scratch
copy of the paper, so published reviews are never touched and no cache is hit.
Recorded per review: success, wall time, input/output tokens of every provider
call (Gemini output includes thinking tokens), and USD at the standard list
prices below.

Quality is scored blind by a judge from a third vendor (OpenAI) that sees the
widest evidence any review call saw (abstract + the first 18,000 characters of
text.md, which the Data Artifacts call reads; the review call reads 12,000) and
the reviews under shuffled labels. Two cheap objective checks run alongside:
empty sections and the share of numbers in the review that occur in text.md
(a heuristic for invented figures, not a fact check).

Usage:
  python pipeline/experiment_review_models.py --papers 6
"""
from __future__ import annotations

import argparse
import contextlib
import json
import random
import re
import shutil
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PIPELINE = ROOT / "pipeline"
sys.path.insert(0, str(PIPELINE))

import run_update_force as engine  # noqa: E402
from lib import text_providers  # noqa: E402
from lib.credentials import resolve_credential  # noqa: E402
from lib.local_llm import LOCAL_LLM_MODEL  # noqa: E402

PAPERS_DIR = ROOT / "docs" / "papers"
OUT_DIR = ROOT / "reports" / "review-model-eval"

# Standard (non-batch) list prices, USD per million tokens, read 2026-12-10 from
# platform.claude.com/docs/en/about-claude/pricing and ai.google.dev pricing.
# Haiku 5.5 is the <=100K-token prompt tier; every call here is far below it.
ARMS = {
    "sonnet-5": {"provider": "anthropic", "model": "claude-sonnet-5", "in": 2.0, "out": 10.0},
    "opus-5": {"provider": "anthropic", "model": "claude-opus-5", "in": 5.0, "out": 25.0},
    "haiku-5.5": {"provider": "anthropic", "model": "claude-haiku-5-5", "in": 0.10, "out": 0.50},
    "sonnet-5.5": {"provider": "anthropic", "model": "claude-sonnet-5-5", "in": 2.0, "out": 10.0},
    "opus-5.5": {"provider": "anthropic", "model": "claude-opus-5-5", "in": 4.0, "out": 20.0},
    "hydrogen": {"provider": "google", "model": "gemini-4-hydrogen", "in": 1.5, "out": 7.5},
    "neon": {"provider": "google", "model": "gemini-4-neon", "in": 3.0, "out": 15.0},
    # Same model with thinking_level=low: default Neon spent up to 15.6k
    # thinking tokens on one Data Artifacts call in the first run.
    "neon-low": {"provider": "google", "model": "gemini-4-neon", "in": 3.0, "out": 15.0, "thinking": "low"},
    # oMLX on this machine: no API charge (electricity not counted).
    "flash-next": {"provider": "local", "model": LOCAL_LLM_MODEL, "in": 0.0, "out": 0.0},
    # Same model reasoning before it answers (production local calls turn it off).
    "flash-next-think": {"provider": "local", "model": LOCAL_LLM_MODEL, "in": 0.0, "out": 0.0, "thinking": "on"},
}
# oMLX applies a response_format grammar from the first token, so under it the
# model never opens its reasoning block (reasoning_tokens stayed 0). The thinking
# arm drops the grammar, keeps the schema in the prompt, and adds room to reason.
LOCAL_REASONING_ALLOWANCE = 16384
# oMLX shares the GPU with whatever else runs locally; keep its load bounded.
_LOCAL_SLOTS = threading.Semaphore(2)
JUDGE_MODEL = "gpt-5.5"
CRITERIA = ("faithfulness", "coverage", "specificity", "insight", "korean_style")
NARRATIVE = ("Essence", "Motivation", "Achievement", "How", "Originality", "Limitation & Further Study")

_local = threading.local()
_real_generate = text_providers.generate_structured
_real_validate = text_providers._validate_selection


def _validate_arm_model(provider, model, capability, credential_ref=None):
    """Experiment-only: admit each arm's model, not just the provider default."""
    if any(a["provider"] == provider and a["model"] == model for a in ARMS.values()):
        return model
    return _real_validate(provider, model, capability, credential_ref)


def _install_thinking_level() -> None:
    """Experiment-only: let an arm set Gemini's thinking level per thread."""
    from google.genai import types
    real = types.GenerateContentConfig

    def config(**kwargs):
        level = getattr(_local, "thinking", None)
        if level:
            kwargs["thinking_config"] = types.ThinkingConfig(thinking_level=level)
        return real(**kwargs)
    types.GenerateContentConfig = config


def _install_local_thinking() -> None:
    """Experiment-only: let a local arm reason before answering."""
    from lib import local_llm
    real = local_llm.chat_request

    def request(system, user, max_tokens, stream, json_schema=None, thinking_budget=0):
        if getattr(_local, "thinking", None) != "on":
            return real(system, user, max_tokens, stream, json_schema, thinking_budget)
        req = real(system, user, max_tokens + LOCAL_REASONING_ALLOWANCE, stream)
        body = json.loads(req.data)
        body["chat_template_kwargs"]["enable_thinking"] = True
        req.data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        return req
    local_llm.chat_request = request


def _recording_generate(*args, **kwargs):
    started = time.time()
    result = _real_generate(*args, **kwargs)
    _local.calls.append({"capability": kwargs.get("capability"), "seconds": round(time.time() - started, 1),
                         **result["usage"]})
    return result


def _eligible_papers(n: int, seed: int) -> list[Path]:
    """Papers with a Zotero record, a long text.md and a Sonnet-5 review, one per topic first."""
    by_topic: dict[str, list[Path]] = {}
    for sidecar in PAPERS_DIR.glob("*/bibliography.json"):
        slug_dir = sidecar.parent
        text = slug_dir / "text.md"
        try:
            meta = json.loads(sidecar.read_text(encoding="utf-8"))
        except ValueError:
            continue
        if ((meta.get("review") or {}).get("model") != "claude-sonnet-5" or not meta.get("zotero", {}).get("title")
                or not text.is_file() or text.stat().st_size < 30_000 or not (slug_dir / "review.md").is_file()):
            continue
        topic = (meta.get("zotero", {}).get("publicationTitle") or "other")[:40]
        by_topic.setdefault(topic, []).append(slug_dir)
    rng = random.Random(seed)
    pools = [sorted(v) for _, v in sorted(by_topic.items())]
    for pool in pools:
        rng.shuffle(pool)
    rng.shuffle(pools)
    picked: list[Path] = []
    while len(picked) < n and any(pools):
        for pool in pools:
            if pool and len(picked) < n:
                picked.append(pool.pop())
    return picked


def _figures(slug_dir: Path) -> list[dict]:
    review = (slug_dir / "review.md").read_text(encoding="utf-8")
    captions = dict(re.findall(r"!\[Figure (\d+)\]\([^)]*\)\s*\n\s*\n\*(.+?)\*", review))
    names = sorted({int(m.group(1)) for p in (slug_dir / "figures").glob("fig*.png")
                    if (m := re.match(r"fig(\d+)\.png$", p.name))})
    return [{"name": str(n), "caption": captions.get(str(n), f"Figure {n}")} for n in names]


def _item(slug_dir: Path) -> dict:
    meta = json.loads((slug_dir / "bibliography.json").read_text(encoding="utf-8"))
    item = dict(meta["zotero"])
    item["creators"] = meta.get("creators") or item.get("creators") or []
    return item


def _run_arm(arm: str, slug_dir: Path, scratch: Path) -> dict:
    spec = ARMS[arm]
    work = scratch / arm / slug_dir.name
    work.mkdir(parents=True)
    shutil.copy2(slug_dir / "text.md", work / "text.md")
    _local.calls = []
    _local.thinking = spec.get("thinking")
    slot = _LOCAL_SLOTS if spec["provider"] == "local" else contextlib.nullcontext()
    with slot:
        started = time.time()
        ok = engine.write_review(_item(slug_dir), str(work), _figures(slug_dir), provider=spec["provider"],
                                 model=spec["model"], cache_dir=str(work / "_cache"))
    calls = _local.calls
    tokens_in = sum(c["input_tokens"] for c in calls)
    tokens_out = sum(c["output_tokens"] for c in calls)
    review = (work / "review.md").read_text(encoding="utf-8") if ok else ""
    return {
        "arm": arm, "slug": slug_dir.name, "ok": bool(ok), "seconds": round(time.time() - started, 1),
        "calls": calls, "input_tokens": tokens_in, "output_tokens": tokens_out,
        "usd": round(tokens_in / 1e6 * spec["in"] + tokens_out / 1e6 * spec["out"], 4),
        "review": review, **_objective(review, (slug_dir / "text.md").read_text(encoding="utf-8")),
    }


_NUM = re.compile(r"(?<![\w.])\d+(?:[.,]\d+)?%?")


def _objective(review: str, text: str) -> dict:
    if not review:
        return {"chars": 0, "empty_sections": None, "numbers": 0, "numbers_in_text": None}
    body = review.split("## Data Artifacts")[0]
    sections = {k.strip(): v for k, v in re.findall(r"^## ([^\n]+)\n(.*?)(?=^## |\Z)", body, re.M | re.S)}
    empty = sum(1 for name in NARRATIVE if not sections.get(name, "").strip())
    narrative = "\n".join(sections.get(name, "") for name in NARRATIVE)
    numbers = [n for n in _NUM.findall(narrative) if not re.fullmatch(r"[1-5]", n)]
    flat = text.replace(",", "")
    grounded = sum(1 for n in numbers if n.replace(",", "").rstrip("%") in flat)
    return {"chars": len(body), "empty_sections": empty, "numbers": len(numbers),
            "numbers_in_text": round(grounded / len(numbers), 2) if numbers else None}


def _judge(slug_dir: Path, results: list[dict], seed: int) -> dict:
    from openai import OpenAI
    ok = [r for r in results if r["ok"]]
    if len(ok) < 2:
        return {}
    labels = "ABCDEFGHIJKL"
    order = ok[:]
    random.Random(f"{seed}:{slug_dir.name}").shuffle(order)
    item = _item(slug_dir)
    from lib.data_artifacts import TEXT_CHARACTER_LIMIT
    excerpt = (slug_dir / "text.md").read_text(encoding="utf-8")[:TEXT_CHARACTER_LIMIT]
    reviews = "\n\n".join(f"=== Review {labels[i]} ===\n{r['review']}" for i, r in enumerate(order))
    score = {"type": "object", "properties": {c: {"type": "integer", "minimum": 1, "maximum": 5} for c in CRITERIA}
             | {"unsupported_claims": {"type": "array", "items": {"type": "string"}},
                "comment": {"type": "string"}},
             "required": [*CRITERIA, "unsupported_claims", "comment"], "additionalProperties": False}
    schema = {"type": "object", "properties": {
        "scores": {"type": "object", "properties": {labels[i]: score for i in range(len(order))},
                   "required": [labels[i] for i in range(len(order))], "additionalProperties": False},
        "ranking": {"type": "array", "items": {"type": "string", "enum": [labels[i] for i in range(len(order))]}},
    }, "required": ["scores", "ranking"], "additionalProperties": False}
    system = (
        "You are a strict reviewer of Korean paper reviews. Judge each review only against the evidence "
        "given (title, abstract, excerpt). Score 1-5: faithfulness (every claim and number supported by the "
        "evidence; invented numbers or results are severe), coverage (problem, method, results, limitations), "
        "specificity (concrete quantitative details from the paper rather than generic statements), insight "
        "(originality and limitation analysis that is specific and correct), korean_style (natural Korean; "
        "technical terms, model and dataset names kept in English as instructed). List each unsupported claim "
        "verbatim (short). Rank all reviews best first. Ignore which model wrote them; the labels are random.")
    user = (f"Title: {item.get('title', '')}\nAbstract: {item.get('abstractNote', '')}\n\nExcerpt:\n{excerpt}\n\n{reviews}")
    client = OpenAI(api_key=resolve_credential("openai"), max_retries=2)
    started = time.time()
    resp = client.chat.completions.create(
        model=JUDGE_MODEL, messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
        response_format={"type": "json_schema", "json_schema": {"name": "judgement", "strict": True, "schema": schema}})
    verdict = json.loads(resp.choices[0].message.content)
    by_arm = {}
    for i, r in enumerate(order):
        s = verdict["scores"][labels[i]]
        by_arm[r["arm"]] = {**{c: s[c] for c in CRITERIA}, "unsupported_claims": s["unsupported_claims"],
                            "comment": s["comment"], "rank": verdict["ranking"].index(labels[i]) + 1}
    return {"by_arm": by_arm, "seconds": round(time.time() - started, 1),
            "judge_tokens": {"input": resp.usage.prompt_tokens, "output": resp.usage.completion_tokens}}


def _table(records: list[dict], judgements: dict, arms: dict) -> str:
    lines = ["| 항목 | " + " | ".join(arms) + " |", "|---|" + "---|" * len(arms)]

    def row(label, fn):
        lines.append(f"| {label} | " + " | ".join(fn(arm) for arm in arms) + " |")

    def runs(arm):
        return [r for r in records if r["arm"] == arm]

    def mean(values):
        values = [v for v in values if v is not None]
        return sum(values) / len(values) if values else None

    def fmt(value, spec="{:.2f}"):
        return "—" if value is None else spec.format(value)

    def judged(arm, key):
        return [j["by_arm"][arm][key] for j in judgements.values() if arm in j.get("by_arm", {})]

    row("성공", lambda a: f"{sum(r['ok'] for r in runs(a))}/{len(runs(a))}")
    for c in CRITERIA:
        row(f"품질: {c} (1–5)", lambda a, c=c: fmt(mean(judged(a, c))))
    row("품질 평균 (1–5)", lambda a: fmt(mean([mean([j["by_arm"][a][c] for c in CRITERIA])
                                              for j in judgements.values() if a in j.get("by_arm", {})])))
    row("평균 순위 (1=최고)", lambda a: fmt(mean(judged(a, "rank"))))
    row("근거 없는 주장 (편당)", lambda a: fmt(mean([len(x) for x in judged(a, "unsupported_claims")]), "{:.1f}"))
    row("본문 숫자 중 원문에 있는 비율", lambda a: fmt(mean([r["numbers_in_text"] for r in runs(a) if r["ok"]])))
    row("빈 섹션 (편당)", lambda a: fmt(mean([r["empty_sections"] for r in runs(a) if r["ok"]]), "{:.1f}"))
    row("리뷰 길이 (자)", lambda a: fmt(mean([r["chars"] for r in runs(a) if r["ok"]]), "{:,.0f}"))
    row("입력 토큰 (편당)", lambda a: fmt(mean([r["input_tokens"] for r in runs(a) if r["ok"]]), "{:,.0f}"))
    row("출력 토큰 (편당, thinking 포함)", lambda a: fmt(mean([r["output_tokens"] for r in runs(a) if r["ok"]]), "{:,.0f}"))
    row("비용 USD (편당)", lambda a: fmt(mean([r["usd"] for r in runs(a) if r["ok"]]), "${:.3f}"))
    row("비용 USD (1,000편 환산)", lambda a: fmt(mean([r["usd"] for r in runs(a) if r["ok"]]) and
                                               mean([r["usd"] for r in runs(a) if r["ok"]]) * 1000, "${:,.0f}"))
    row("소요 시간 (편당, 초)", lambda a: fmt(mean([r["seconds"] for r in runs(a) if r["ok"]]), "{:.0f}"))
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--papers", type=int, default=6)
    parser.add_argument("--seed", type=int, default=20261210)
    parser.add_argument("--arms", default=",".join(ARMS))
    parser.add_argument("--from", dest="saved", type=Path,
                        help="reuse a previous run's papers and reviews; generate only the --arms it lacks, "
                             "then score every review together (saved arms no longer in ARMS, e.g. a "
                             "deleted local model, are scored from their saved reviews)")
    args = parser.parse_args()
    arms = [a for a in args.arms.split(",") if a in ARMS]
    if args.saved:
        saved = json.loads(args.saved.read_text(encoding="utf-8"))
        papers = [PAPERS_DIR / s for s in saved["papers"]]
        records = saved["records"]
        specs = {**ARMS, **{k: v for k, v in saved["arms"].items() if k not in ARMS}}
    else:
        papers, records, specs = _eligible_papers(args.papers, args.seed), [], ARMS
    done = {(r["arm"], r["slug"]) for r in records}
    todo = [(arm, p) for p in papers for arm in arms if (arm, p.name) not in done]
    print(f"[eval] {len(papers)} papers, {len(records)} saved reviews, {len(todo)} to generate: "
          + ", ".join(p.name[:40] for p in papers), flush=True)
    text_providers._validate_selection = _validate_arm_model
    text_providers.generate_structured = _recording_generate
    _install_thinking_level()
    _install_local_thinking()
    scratch = Path(tempfile.mkdtemp(prefix="review-eval-"))
    with ThreadPoolExecutor(max_workers=10) as pool:
        futures = [pool.submit(_run_arm, arm, p, scratch) for arm, p in todo]
        for fut in futures:
            r = fut.result()
            records.append(r)
            print(f"[eval] {r['arm']:9s} {r['slug'][:40]:40s} ok={r['ok']} {r['seconds']}s "
                  f"in={r['input_tokens']} out={r['output_tokens']} ${r['usd']}", flush=True)
    _report(papers, records, args.seed, time.strftime("%Y%m%d-%H%M%S"), specs)
    print(f"[eval] scratch reviews in {scratch}")


def _report(papers: list[Path], records: list[dict], seed: int, stamp: str, arms: dict) -> None:
    judgements = {}
    for p in papers:
        try:
            judgements[p.name] = _judge(p, [r for r in records if r["slug"] == p.name], seed)
            print(f"[eval] judged {p.name[:40]}", flush=True)
        except Exception as exc:  # a judge failure must not lose the generated reviews
            print(f"[eval] judge failed for {p.name}: {exc}", flush=True)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    (OUT_DIR / f"{stamp}.json").write_text(json.dumps({"arms": arms, "judge": JUDGE_MODEL, "papers": [p.name for p in papers],
                                                     "records": records, "judgements": judgements},
                                                    ensure_ascii=False, indent=1), encoding="utf-8")
    table = _table(records, judgements, arms)
    (OUT_DIR / f"{stamp}.md").write_text(table + "\n", encoding="utf-8")
    print(table)
    print(f"[eval] wrote {OUT_DIR / stamp}.json/.md")


if __name__ == "__main__":
    from _env_guard import force_py312
    force_py312()
    main()
