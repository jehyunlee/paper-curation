"""Compare keyword and fused paper search on fixed targets, without model calls."""
import argparse
import json
from pathlib import Path
import sys
from time import perf_counter

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from kg import chat, snapshots


def check_views(corpus, version):
    """Recompute every display scope and check the exact node IDs served to the browser."""
    folder = snapshots.resolve(corpus.root)
    catalog = json.loads((folder / "catalog.json").read_bytes())
    if version != folder.name or catalog.get("snapshot_id") != version:
        raise ValueError("The active generation changed during evaluation")
    for topic, entries in ((False, catalog["views"]), (True, catalog["topics"])):
        for row in entries:
            scope = {"mode": "topic", "topic": row["id"]} if topic else {"mode": row["id"]}
            view = corpus._view({**scope, "snapshot_id": version})
            path = (folder / row["file"]).resolve()
            if not path.is_relative_to(folder / "views"):
                raise ValueError("Unexpected view path")
            frame = json.loads(path.read_bytes())
            if (frame["metadata"]["snapshot_id"] != version or
                    {n["id"] for n in frame["nodes"]} != view["view_nodes"] or
                    len(frame["nodes"]) != row["node_count"] or len(frame["edges"]) != row["edge_count"]):
                raise ValueError("Graph view does not match the server index")
            del frame
    if snapshots.resolve(corpus.root) != folder:
        raise ValueError("Graph changed during evaluation")
    return len(catalog["views"]) + len(catalog["topics"])


def _measure(view, scores, relevant, seconds):
    keys = sorted((k for k in scores if view["nodes"][k]["kind"] == "paper"),
                  key=lambda k: (-scores[k], k not in view["view_nodes"], k))
    order = [view["nodes"][key]["slug"] for key in keys]
    rank = next((i for i, slug in enumerate(order, 1) if slug in relevant), None)
    return {"rank": rank, "recall@5": len(set(order[:5]) & relevant) / len(relevant),
            "hit@1": int(rank == 1), "mrr@10": 1 / rank if rank and rank <= 10 else 0,
            "ms": round(1000 * seconds, 2)}


def evaluate(corpus, queries, *, baseline_only=False):
    if not baseline_only:
        from kg import retrieval
    generation = snapshots.resolve(corpus.root)
    scope = {"snapshot_id": generation.name} if generation != corpus.root else {}
    view = corpus._view(scope)
    present = {node["slug"] for node in view["nodes"].values() if node["kind"] == "paper"}
    rows = []
    for item in queries:
        question, relevant = item["question"], set(item["relevant"])
        if not question.strip() or not relevant:
            raise ValueError("Each query needs a question and one or more relevant paper slugs")
        if not relevant <= present:
            raise ValueError("The current KG is missing a target paper. Use --queries for this corpus.")
        start = perf_counter()
        terms = chat._terms(question)
        scores, _ = corpus._scores(view, terms)
        elapsed = perf_counter() - start
        row = {"question": question, "before": _measure(view, scores, relevant, elapsed)}
        if not baseline_only:
            start = perf_counter()
            result, _, diagnostics = retrieval.fuse(
                view, question, terms, scores, root=corpus.root, semantic=False)
            row["after"] = _measure(view, result, relevant, elapsed + perf_counter() - start)
            row["diagnostics"] = diagnostics
            start = perf_counter()
            repeated, _ = corpus._scores(view, terms)
            again, _, _ = retrieval.fuse(view, question, terms, repeated, root=corpus.root, semantic=False)
            row["repeat_ms"] = round(1000 * (perf_counter() - start), 2)
            if again != result:
                raise ValueError("Inconsistent scores for a repeated question")
        rows.append(row)
    if not rows:
        raise ValueError("Empty evaluation set")
    report = {"queries": len(rows), "snapshot_id": view["metadata"].get("snapshot_id"), "results": rows}
    if not baseline_only:
        report["repeat_ms"] = round(sum(r["repeat_ms"] for r in rows) / len(rows), 2)
    for mode in (["before"] if baseline_only else ["before", "after"]):
        report[mode] = {metric: round(sum(r[mode][metric] for r in rows) / len(rows), 4)
                        for metric in ("hit@1", "recall@5", "mrr@10", "ms")}
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--kg-root", type=Path, default=Path(__file__).resolve().parent)
    parser.add_argument("--papers-dir", type=Path)
    parser.add_argument("--queries", type=Path, default=Path(__file__).with_name("search_queries.json"))
    parser.add_argument("--baseline-only", action="store_true")
    parser.add_argument("--check-views", action="store_true", help="Also match each browser view against the server")
    args = parser.parse_args()
    corpus = chat.GraphCorpus(args.kg_root, args.papers_dir or args.kg_root.parent / "docs" / "papers")
    report = evaluate(corpus, json.loads(args.queries.read_text(encoding="utf-8")),
                      baseline_only=args.baseline_only)
    if args.check_views:
        report["views_checked"] = check_views(corpus, report["snapshot_id"])
    print(json.dumps(report, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
