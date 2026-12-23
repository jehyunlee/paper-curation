"""The bibliography release gate must finalize cross-table invariants before checking."""
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

PIPELINE = Path(__file__).resolve().parents[1]
if str(PIPELINE) not in sys.path:
    sys.path.insert(0, str(PIPELINE))

import run_update_force as engine


def _record(helper):
    calls = []
    helper(lambda name, command, timeout: calls.append((name, command, timeout)))
    return calls


class BibliographyReleaseStepsTests(unittest.TestCase):
    def test_build_steps_finalize_after_incremental_build(self):
        calls = _record(engine.run_bibliography_build_steps)

        self.assertEqual(
            [name for name, _command, _timeout in calls],
            [
                "setup_affiliation_sources",
                "build_bibliography_db",
                "finalize_bibliography_db",
            ],
        )
        self.assertEqual(
            calls[2][1],
            [
                "python",
                "pipeline/build_bibliography_db.py",
                "--finalize",
                "--no-email",
            ],
        )

    def test_publish_steps_import_then_strict_check_then_kg_then_push(self):
        with patch.object(engine.kg_refresh, "verify") as verify:
            calls = _record(engine.run_bibliography_publish_steps)

        self.assertEqual(
            [name for name, _command, _timeout in calls],
            [
                "sync_paper_connections",
                "check_bibliography_db",
                "build_knowledge_graph",
                "sync_bibliography_db (push)",
            ],
        )
        self.assertEqual(calls[0][1], ["python", "pipeline/sync_paper_connections.py", "--import"])
        self.assertEqual(calls[1][1][-1], "--strict")
        self.assertEqual(Path(calls[2][1][1]).name, "build_knowledge_graph.py")
        self.assertIn("--refresh", calls[2][1])
        verify.assert_called_once_with(Path(engine.PAPERS_DIR).resolve(), ())

    def test_stale_local_graph_is_reported_before_remote_sync(self):
        names = []
        with patch.object(engine.kg_refresh, "verify", side_effect=ValueError("stale")) as verify:
            with self.assertRaisesRegex(ValueError, "stale"):
                engine.run_bibliography_publish_steps(lambda name, *_: names.append(name), reviewed={"042_New"})
        self.assertEqual(names[-1], "build_knowledge_graph")
        verify.assert_called_once_with(Path(engine.PAPERS_DIR).resolve(), {"042_New"})

    def test_connection_import_waits_for_cross_refresh(self):
        # `_cross` only admits papers already in a topic search index, so the
        # import must follow build_search_index and the `_cross` refresh.
        source = Path(engine.__file__).read_text(encoding="utf-8")
        main_body = source[source.index("def main("):]
        order = [main_body.index(marker) for marker in (
            "run_bibliography_build_steps(run_step)",
            "_search_index_command(topic)",
            "run_cross_view_refresh(run_step, topic)",
            "run_bibliography_publish_steps(run_step, reviewed=newly_completed)",
        )]
        self.assertEqual(order, sorted(order))


if __name__ == "__main__":
    unittest.main()
