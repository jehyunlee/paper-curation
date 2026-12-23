"""Repeat an offline retrieval on one snapshot and check that evidence stays identical."""
import argparse
import hashlib
import json
from pathlib import Path
import statistics
import time

from . import snapshots
from .chat import GraphCorpus


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    root = Path(__file__).resolve().parent
    parser.add_argument("--kg-root", type=Path, default=root)
    parser.add_argument("--papers-dir", type=Path, default=root.parent / "docs/papers")
    parser.add_argument("--question-file", type=Path, help="UTF-8, one question. No question text is printed.")
    parser.add_argument("--repeat", type=int, choices=range(1, 21), default=4)
    args = parser.parse_args()
    question = (args.question_file.read_text(encoding="utf-8").strip() if args.question_file else
                "2025년과 2026년 AI for Science 연구 동향은 어떻게 달라졌어?")
    if not question:
        parser.error("Empty question")
    corpus = GraphCorpus(args.kg_root, args.papers_dir)
    active = snapshots.resolve(corpus.root)
    scope = {"snapshot_id": active.name} if active != corpus.root else {}
    start = time.perf_counter()
    revision = corpus.revision(scope)
    corpus._view(scope)
    load = time.perf_counter() - start
    times, digests = [], set()
    for _ in range(args.repeat + 1):
        start = time.perf_counter()
        result = corpus.retrieve(question, [], scope, allow_embeddings=False)
        times.append(round((time.perf_counter() - start) * 1000, 2))
        content = json.dumps(result, sort_keys=True, ensure_ascii=False).encode()
        digests.add(hashlib.sha256(content).hexdigest())
    corpus.check_revision(scope, revision)
    print(json.dumps(dict(scope=scope, route=result[2]["retrieval"], graph_load_ms=round(load * 1000, 2),
                          first_ms=times[0], repeat_median_ms=statistics.median(times[1:]),
                          repeat_ms=times[1:], stable=len(digests) == 1, sha256=sorted(digests))))
    return int(len(digests) != 1)


if __name__ == "__main__":
    raise SystemExit(main())
