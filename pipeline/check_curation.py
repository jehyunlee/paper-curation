"""Run local publication, identity, KG and question checks without changing the corpus."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[1]
SUITES = ("kg.test_scope", "kg.test_inquiry", "kg.test_research", "kg.test_institutions",
          "kg.test_landscape", "kg.test_build_knowledge_graph", "kg.test_audit",
          "kg.test_benchmark", "kg.test_doi_recovery", "kg.test_recover_evidence", "kg.test_query_intent", "kg.test_chat_stream",
          "kg.test_citations", "kg.test_concepts", "kg.test_claim_evidence", "kg.test_retrieval",
          "kg.test_graph_store", "kg.test_generations", "kg.test_snapshot_requests", "kg.test_offline_workflow",
          "pipeline.tests.test_paper_identity", "pipeline.tests.test_doi_status",
          "pipeline.tests.test_author_reconciliation", "pipeline.tests.test_public_assets")


def run(*args):
    result = subprocess.run([sys.executable, "-B", *args], cwd=ROOT, text=True,
                            stdout=subprocess.PIPE, stderr=sys.stderr)
    if result.returncode:
        raise RuntimeError(f"{args[0]} exited {result.returncode}")
    return result.stdout


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--strict", action="store_true", help="Also fail on unresolved cases")
    parser.add_argument("--evaluate", action="store_true", help="Compare keyword and hybrid retrieval on local questions")
    parser.add_argument("--stage", action="store_true", help="Validate a temporary public site, without uploading")
    parser.add_argument("--report", type=Path, help="Write a private KG report, e.g. .cache/kg-audit.json")
    args = parser.parse_args(argv)
    result, failures = {}, []
    commands = {
        "publication": ["pipeline/check_public_assets.py"] + (["--stage"] if args.stage else []),
        "papers": ["pipeline/audit_paper_identity.py"],
        "kg": ["kg/audit.py"] + (["--report", str(args.report.absolute())] if args.report else []),
        "snapshot": ["kg/build_knowledge_graph.py", "--check"],
        "regressions": ["-m", "unittest", *SUITES],
    }
    if args.evaluate:
        commands["search"] = ["kg/evaluate_search.py", "--check-views"]
    for name, command in commands.items():
        try:
            output = run(*command)
            summary = {"status": "ok"} if name == "regressions" else json.loads(output)
            if name == "search":
                summary.pop("results")
                if any(summary["after"][key] < summary["before"][key]
                       for key in ("hit@1", "recall@5", "mrr@10")):
                    failures.append(name)
            if name == "papers":
                summary["conflicts"] = len(summary["conflicts"])
                summary["duplicate_groups"] = len(summary.pop("duplicates"))
                if summary["changed"] or (args.strict and summary["conflicts"]):
                    failures.append(name)
            if name == "kg":
                if summary["integrity_errors"] or summary["warnings"] or (args.strict and summary["unresolved"]):
                    failures.append(name)
            result[name] = summary
        except (OSError, RuntimeError, ValueError, KeyError) as exc:
            result[name] = {"error": str(exc)}
            failures.append(name)
    result["failed_checks"] = failures
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return int(bool(failures))


if __name__ == "__main__":
    raise SystemExit(main())
