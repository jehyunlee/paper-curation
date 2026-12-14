"""Check offline vectors, embed locally with --embed, or rerank locally with --live."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from time import perf_counter

ROOT = Path(__file__).resolve().parents[1]
if not __package__:
    sys.path[:0] = [str(ROOT), str(ROOT / "pipeline")]
from kg import chat, retrieval, snapshots


def diagnose(root, *, question=None, timeout=15, seed=None, embed=False):
    root = Path(root).resolve()
    papers = root.parent / "docs" / "papers" / "_papers_index.json"
    db = root.parent / ".cache" / "bibliography.sqlite3"
    started = perf_counter()
    current = snapshots.resolve(root)
    version = current.name if current != root else None
    report = {"snapshot_id": version, "freshness": snapshots.freshness(root, papers, db),
              "live": question is not None}
    if question is None or embed:
        view = {"metadata": {"snapshot_id": version}, "nodes": {
            paper["slug"]: {"kind": "paper", "slug": paper["slug"], "label": paper.get("title"),
                            "doi": paper.get("doi")}
            for paper in json.loads(papers.read_bytes())}}
        report.update(corpus_papers=len(view["nodes"]), mode="static_review_vectors")
        if embed:
            from pipeline.lib.local_embed import LOCAL_EMBED_MODEL
            report.update(mode="loopback_embedding", model=LOCAL_EMBED_MODEL)
            if report["freshness"] != "fresh":
                return {**report, "status": "stale"}
        scores, state = retrieval.inspect_vectors(view, root, diagnostics=report, seed=seed,
                                                  question=question if embed else None, timeout=timeout)
        matches = [{"slug": key, "cosine": round(score, 5)} for key, score in scores.items()]
    else:
        report.update(mode="omlx_reranking", model=chat_model())
        if report["freshness"] != "fresh":
            return {**report, "status": "stale"}
        corpus = chat.GraphCorpus(root, papers.parent)
        scope = {"snapshot_id": version}
        view = corpus._view(scope)
        terms = chat._terms(question)
        scores, _ = corpus._scores(view, terms)
        scores, paths, _ = retrieval.fuse(view, question, terms, scores, root=root, semantic=False)
        def order():
            return [k for k in retrieval._rank(scores) if view["nodes"][k]["kind"] == "paper"][:12]
        before = order()
        if snapshots.resolve(root) != current or snapshots.freshness(root, papers, db) != "fresh":
            return {**report, "status": "stale"}
        begin = perf_counter()
        state, selected = retrieval.rerank_omlx(view, question, scores, paths, timeout=timeout)
        report.update(rerank_ms=round(1000 * (perf_counter() - begin), 2), selected=len(selected))
        matches = [{"slug": view["nodes"][key]["slug"], "before": before.index(key) + 1,
                    "after": rank, "selected": key in selected} for rank, key in enumerate(order(), 1)]
    if snapshots.resolve(root) != current:
        state, matches = "stale", []
    report.update(status=state, elapsed_ms=round(1000 * (perf_counter() - started), 2), matches=matches)
    return report


def chat_model():
    from kg.chat_models import MODELS
    return MODELS["local"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--kg-root", type=Path, default=ROOT / "kg")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--live", action="store_true", help="Use oMLX Qwen to rerank at most 12 KG papers.")
    mode.add_argument("--embed", action="store_true", help="Embed one query with Qwen3-Embedding through local Ollama.")
    mode.add_argument("--neighbors", metavar="SLUG", help="Inspect static review similarity to an existing paper.")
    parser.add_argument("--question", default="연구 논문 심사에서 오류를 탐지하는 방법")
    parser.add_argument("--timeout", type=float, default=15)
    args = parser.parse_args()
    if not 0 < args.timeout <= 120 or not args.question.strip():
        parser.error("A non-empty question and a timeout up to 120 seconds are required")
    try:
        result = diagnose(args.kg_root, question=args.question if args.live or args.embed else None,
                          timeout=args.timeout, seed=args.neighbors, embed=args.embed)
    except (OSError, ValueError, KeyError, TypeError, chat.ChatError):
        result = {"status": "corpus_unavailable", "live": args.live or args.embed}
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["status"] in {"ready", "neighbors", "omlx", "local"} else 1


if __name__ == "__main__":
    raise SystemExit(main())
