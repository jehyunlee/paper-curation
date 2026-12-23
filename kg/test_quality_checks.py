"""Exercise post-publication checks on temporary registered papers without networking."""
import contextlib
import io
import sys
import unittest
from unittest.mock import patch

from kg import build_knowledge_graph as builder, feedback, quality_checks, test_chat


class QualityCheckTests(unittest.TestCase):
    def setUp(self):
        self.case = test_chat.ChatTests()
        self.case.setUp()
        self.addCleanup(self.case.tearDown)
        self.root, self.papers = self.case.kg, self.case.papers

    def test_check_count_identifiers_and_explicit_replay(self):
        nodes = self.case.nodes
        nodes[0].update(doi="10.1234/agent", doi_status="verified")
        nodes[1].update(doi="10.1234/disputed", doi_status="conflict")
        self.case.set_graph(nodes, [])
        report = quality_checks.check(self.root, self.papers)
        self.assertTrue(report["count_ok"])
        self.assertEqual((report["doi_checks"], report["doi_passed"]), (1, 1))
        self.assertEqual(report["feedback"], {})
        feedback.save(self.root, dict(rating="helpful", route="general", question="Agent chemistry",
                                      targets=["absent"]))
        with contextlib.redirect_stderr(io.StringIO()) as log:
            self.assertEqual(quality_checks.report(self.root, self.papers), 1)
        self.assertNotIn("Agent chemistry", log.getvalue())
        self.assertNotIn("absent", log.getvalue())

    def test_run_only_after_publication(self):
        new = self.root / "new"
        new.mkdir()
        (new / "metadata.json").write_text("{}")
        with (patch.object(sys, "argv", ["build", "--refresh", "--output", str(self.root)]),
              patch.object(builder.snapshots, "publish", return_value=new),
              patch.object(builder.snapshots, "resolve", side_effect=[self.root, new]),
              patch.object(quality_checks, "report") as report, contextlib.redirect_stdout(io.StringIO())):
            self.assertEqual(builder.main(), 0)
            self.assertEqual(builder.main(), 0)
            report.assert_called_once_with(self.root, builder.INDEX.parent)
