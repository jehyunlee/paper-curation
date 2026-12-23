"""Run synthetic KG, identity, connection and publication tests without network access."""
from __future__ import annotations

import os
from pathlib import Path
import socket
import sys
import unittest


ROOT = Path(__file__).resolve().parents[1]
KG = (
    "build_knowledge_graph", "audit", "generations", "snapshot_requests", "scope", "institutions",
    "benchmark", "doi_recovery", "recover_evidence", "query_intent", "topic_contrast", "chat_stream",
    "discovery", "opportunities", "answer_scope", "answer_methods", "answer_quality", "feedback", "quality_checks",
    "claim_evidence", "retrieval", "citations", "concepts", "graph_store", "offline_workflow", "inquiry",
    "research", "comparison", "landscape", "answer_plan", "chat.ChatTests",
)
PIPELINE = (
    "public_assets", "check_public_assets", "deploy_flow", "deploy_connection_view",
    "run_feature.FeatureRunnerTests.test_publication_requires_explicit_confirmation_even_with_keys",
    "run_feature.FeatureRunnerTests.test_publish_plan_rejects_private_topics_before_credentials",
    "run_feature.FeatureRunnerTests.test_publish_plan_and_command_share_the_public_scope",
    "author_reconciliation", "doi_status", "paper_identity", "paper_connections",
    "connections_bidirectional", "paper_topic_views", "relation_explanations",
)


def _cases(suite):
    for test in suite:
        if isinstance(test, unittest.TestSuite):
            yield from _cases(test)
        else:
            yield test


def main():
    if sys.version_info[:2] != (3, 12):
        raise SystemExit("Use Python 3.12 for KG checks.")
    sys.path.insert(0, str(ROOT))
    os.environ.pop("KG_LOCAL_EMBED", None)
    os.environ.pop("KG_LOCAL_RERANK", None)
    # Optional urllib3 probes ::1 at import. Present an offline IPv4-only host
    # so that a fully provisioned workstation has the same no-bind guard as CI.
    socket.has_ipv6 = False
    attempts = set()

    def forbid_network_and_processes(event, args):
        if event in {"socket.connect", "socket.bind", "socket.getaddrinfo", "socket.sendto",
                     "urllib.Request", "subprocess.Popen", "os.system", "os.posix_spawn"}:
            attempts.add(event)
            raise RuntimeError(f"Offline test attempted {event}")

    sys.addaudithook(forbid_network_and_processes)
    names = [f"kg.test_{name}" for name in KG]
    names.extend(f"pipeline.tests.test_{name}" for name in PIPELINE)
    tests = unittest.defaultTestLoader.loadTestsFromNames(names)
    # Modules reuse TestCase fixtures. Run each inherited/imported test ID only once.
    distinct = {test.id(): test for test in _cases(tests)}
    result = unittest.TextTestRunner(buffer=True).run(unittest.TestSuite(distinct.values()))
    if attempts:
        print("Blocked offline operations:", sorted(attempts), file=sys.stderr)
    return int(not result.wasSuccessful() or bool(result.skipped) or bool(attempts) or not result.testsRun)


if __name__ == "__main__":
    raise SystemExit(main())
