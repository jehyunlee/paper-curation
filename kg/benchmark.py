"""Retrieval evaluation without answer generation. Offline by default.

python -m kg.benchmark generate
python -m kg.benchmark evaluate --split dev
python -m kg.benchmark evaluate --split dev --local-embed --output .cache/kg-maintenance/p4/local.json
python -m kg.benchmark evaluate --split heldout --output .cache/kg-maintenance/p4/heldout.json
"""
import argparse
from collections import Counter
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

from .benchmark_cases import generate

ROOT = Path(__file__).resolve().parents[1]
PRIVATE = ROOT / ".cache/kg-maintenance/p4"


def write_private(path, obj):
    path = path.resolve()
    if path.suffix != ".json" or any(path.is_relative_to(ROOT / name) for name in ("kg", "docs")):
        raise ValueError("choose a private JSON output outside docs and kg")
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as fp:
        tmp = Path(fp.name)
        try:
            json.dump(obj, fp, ensure_ascii=False, indent=2, allow_nan=False)
            fp.write("\n")
            fp.close()
            os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    build = sub.add_parser("generate")
    build.add_argument("--db", type=Path, default=ROOT / ".cache/bibliography.sqlite3")
    build.add_argument("--seed", type=int, default=41)
    build.add_argument("--output", type=Path, default=PRIVATE / "benchmark.json")
    run = sub.add_parser("evaluate")
    run.add_argument("--input", type=Path, default=PRIVATE / "benchmark.json",
                     help="Generated benchmark or a JSON list of question/slug/quote objects "
                          "with optional review section. Lists are held out.")
    run.add_argument("--output", type=Path, default=PRIVATE / "results.json")
    run.add_argument("--kg-root", type=Path, default=ROOT / "kg")
    run.add_argument("--split", choices=["all", "dev", "heldout"], default="all")
    run.add_argument("--local-embed", action="store_true",
                     help="Enable production loopback query embeddings and report semantic coverage.")
    for cmd in (build, run):
        cmd.add_argument("--papers-dir", type=Path, default=ROOT / "docs/papers")
    args = parser.parse_args()
    if args.command == "generate":
        data = generate(args.papers_dir, args.db, args.seed)
        summary = Counter(q["task"] for q in data["cases"])
    else:
        from .benchmark_eval import evaluate
        if args.output.resolve() == args.input.resolve():
            parser.error("keep the benchmark and evaluation in separate files")
        try:
            data = evaluate(json.loads(args.input.read_bytes()), args.kg_root, args.papers_dir, args.split,
                            local_embed=args.local_embed)
        except ValueError as exc:
            parser.error(str(exc))
        summary = data["summary"]
    write_private(args.output, data)
    print(json.dumps(summary, ensure_ascii=False))


if __name__ == "__main__":
    main()
