"""Offline smoke checks for a newly published local KG snapshot."""
from collections import Counter
import json
from pathlib import Path
import re
import sys

if __package__:
    from . import chat, feedback, snapshots
else:
    import chat, feedback, snapshots


def check(root, papers):
    root = Path(root).resolve()
    active = snapshots.resolve(root)
    scope = {} if root == active else {"snapshot_id": active.name}
    corpus = chat.GraphCorpus(root, papers)
    revision = corpus.revision(scope)
    nodes = corpus._view(scope)["nodes"]
    records = {k: n for k, n in nodes.items() if n["kind"] == "paper"}
    _, _, counts = corpus.retrieve("등록 논문은 몇 편이야?", [], scope, allow_embeddings=False)
    count_ok = counts.get("retrieval") == "registry-count" and counts.get("matched_count") == len(records)
    frequency = Counter((n.get("doi") or "").casefold() for n in records.values())
    verified = []
    for key, node in records.items():
        doi = node.get("doi") or ""
        if (node.get("doi_status") == "verified" and frequency[doi.casefold()] == 1
                and re.fullmatch(r"10\.\d{4,9}/[a-zA-Z0-9._-]+", doi)):
            verified.append((node.get("date") or "", key, doi))
    tested = sorted(verified, reverse=True)[:3]
    passed = 0
    for _, key, doi in tested:
        _, refs, context = corpus.retrieve(f"DOI {doi} 제목?", [], scope, allow_embeddings=False)
        passed += (context["retrieval"] == "doi-lookup" and [c["node_id"] for c in refs] == [key])
    corpus.check_revision(scope, revision)
    result = dict(count_ok=count_ok, doi_checks=len(tested), doi_passed=passed)
    result["feedback"] = feedback.check(root, papers, corpus=corpus)
    corpus.check_revision(scope, revision)
    return result


def report(root, papers):
    """Do not undo a complete graph publication on an optional replay failure."""
    try:
        results = check(root, papers)
        print("KG quality " + json.dumps(results, sort_keys=True), file=sys.stderr)
        replay = results["feedback"]
        if (not results["count_ok"] or results["doi_passed"] != results["doi_checks"]
                or replay.get("replay_errors") or replay.get("invalid_rows")
                or replay.get("replayed") != replay.get("agreement_at_5")):
            print("KG 품질 검사에서 확인할 항목이 있습니다.", file=sys.stderr)
            return 1
    except Exception:
        print("KG 품질 검사 실패. python -m kg.quality_checks 로 다시 확인하세요.", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    directory = Path(__file__).resolve().parent
    raise SystemExit(report(directory, directory.parent / "docs/papers"))
