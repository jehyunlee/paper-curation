"""Offline feedback tests with temporary files and a synthetic graph."""
from contextlib import redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
import stat
import tempfile
import unittest
from unittest.mock import patch

from kg import chat, feedback, test_chat


RATING = dict(rating="helpful", route="general")
OPT_IN = dict(RATING, question="Agent chemistry", targets=["paper-a"])


class FeedbackTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.kg = self.root / "kg"
        self.kg.mkdir()
        self.log = self.root / ".cache/kg-maintenance/feedback/events.jsonl"

    def test_no_log_no_creation_and_no_graph_for_rating_only(self):
        with patch.object(chat, "GraphCorpus") as corpus:
            self.assertEqual(feedback.check(self.kg, self.root), {})
            self.assertFalse(self.log.parent.exists())
            self.assertEqual(feedback.save(self.kg, RATING), {"saved": True})
            self.assertEqual(json.loads(self.log.read_bytes()), RATING)
            self.assertEqual(stat.S_IMODE(self.log.stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(self.log.parent.stat().st_mode), 0o700)
            for failure in feedback.FAILURES:
                feedback.save(self.kg, dict(OPT_IN, rating=failure))
            feedback.save(self.kg, dict(OPT_IN, question="이 논문의 다른 결과는?"))
            feedback.save(self.kg, dict(OPT_IN, question="현재 토픽의 대표 논문은?"))
            feedback.save(self.kg, dict(OPT_IN, route="whole-kg-and-files"))
            feedback.save(self.kg, dict(RATING, question="질문만 저장"))
            with self.log.open("ab") as f:
                f.write(b'{"rating":"private"}\ninvalid\n')
            counts = feedback.check(self.kg, self.root)
            self.assertEqual(counts["failures"], {name: 1 for name in feedback.FAILURES})
            self.assertEqual(counts["replayed"], 0)
            self.assertEqual(counts["invalid_rows"], 2)
            self.assertNotIn("private", str(counts))
            corpus.assert_not_called()

    def test_invalid_payloads_never_reach_disk(self):
        values = [None, [], {}, dict(RATING, extra="unknown"), dict(RATING, rating=[]),
                  dict(RATING, route=["general"]), dict(RATING, route="secret text"),
                  dict(RATING, targets=["paper-a"])]
        for value in (None, "", 1, " \t", "x" * 4001, "\u202e hidden", "abc\x00def",
                      "API_KEY=private", "sk-test-secret-000", "Bearer abc123",
                      "me@example.org", "file:///Users/a", "github_pat_private"):
            values.append(dict(OPT_IN, question=value))
        for value in (None, "paper-a", [1], ["a", "a"], ["."], ["../a"], ["/path"], ["a\\b"],
                      ["sk-secret-key"], ["name\n"], list("abcdef")):
            values.append(dict(OPT_IN, targets=value))
        for i, value in enumerate(values):
            with self.subTest(i=i), self.assertRaises(ValueError):
                feedback.save(self.kg, value)
        self.assertFalse(self.log.exists())

    def test_linked_directories_linked_logs_and_public_log_rejected(self):
        target = self.root / "target"
        target.mkdir(mode=0o700)
        for directory in [self.root / ".cache", self.log.parent.parent, self.log.parent]:
            directory.symlink_to(target)
            with self.assertRaises(OSError):
                feedback.save(self.kg, RATING)
            directory.unlink()
            directory.mkdir(mode=0o700)
        outside = target / "file"
        outside.touch(mode=0o600)
        self.log.symlink_to(outside)
        for hard in (False, True):
            if hard:
                self.log.unlink()
                self.log.hardlink_to(outside)
            with self.assertRaises(OSError):
                feedback.save(self.kg, RATING)
            with self.assertRaises(OSError):
                feedback.check(self.kg, self.root)
        self.assertEqual(outside.read_bytes(), b"")
        self.log.unlink()
        self.log.touch()
        self.log.chmod(0o644)
        with self.assertRaises(OSError):
            feedback.save(self.kg, RATING)

    def test_top_five_distinct_papers_exclude_graph_and_never_send_targets(self):
        for question in ["same", "same", "different", "error"]:
            feedback.save(self.kg, dict(OPT_IN, question=question, targets=["paper-5"]))
        def retrieve(question, history, scope, *, allow_embeddings):
            self.assertEqual(history, [])
            self.assertEqual(scope, {"snapshot_id": "version"})
            self.assertIs(allow_embeddings, False)
            if question == "error":
                raise chat.ChatError(400, "private")
            ids = [1, 1, 2, 3, 4] + ([5] if question == "same" else [6, 5])
            return [], [dict(kind="graph"), *(dict(kind="paper", node_id=i) for i in ids)], {}
        (self.kg / "snapshots/version").mkdir(parents=True)
        (self.kg / "current.json").write_text('{"snapshot_id":"version"}')
        with patch.object(chat, "GraphCorpus") as corpus:
            instance = corpus.return_value
            instance._view.return_value = dict(nodes={n: dict(kind="paper", slug=f"paper-{n}") for n in range(1, 7)})
            instance.retrieve.side_effect = retrieve
            counts = feedback.check(self.kg, self.root)
            self.assertEqual(counts["ratings"], {"helpful": 4})
            self.assertEqual(counts["replayed"], 2)
            self.assertEqual(counts["agreement_at_5"], 1)
            self.assertEqual(counts["replay_errors"], 1)
            instance.check_revision.assert_called_once()

    def test_cli_real_synthetic_graph_prints_aggregates_only(self):
        case = test_chat.ChatTests()
        case.setUp()
        self.addCleanup(case.tearDown)
        feedback.save(case.kg, OPT_IN)
        output = StringIO()
        args = ["feedback", "--kg-root", str(case.kg), "--papers-dir", str(case.papers)]
        with patch("sys.argv", args), patch.dict(os.environ, KG_LOCAL_EMBED="1"), redirect_stdout(output):
            feedback.main()
        self.assertNotRegex(output.getvalue(), "Agent|chemistry|paper-a|question|targets")
        self.assertEqual(json.loads(output.getvalue())["agreement_at_5"], 1)
