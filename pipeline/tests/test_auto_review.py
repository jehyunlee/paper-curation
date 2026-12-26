"""Zotero watcher transactions use a real temporary index and a stubbed review engine."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from pipeline import auto_review as auto
import refresh_paper_connections
import refresh_paper_views


class AutoReviewTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.folder = root / "cache"
        self.papers = root / "papers"
        self.papers.mkdir()
        self.index = self.papers / "_papers_index.json"
        self.index.write_text("[]")
        self.topic = "ai4s+scisci"
        self.enterContext(patch.object(auto, "scope", return_value=(self.topic, {"ai4s": "A", "scisci": "S"})))
        self.enterContext(patch.object(auto.zotero_intake, "baseline", return_value={"OLD1"}))
        self.enterContext(patch.object(auto.zotero_intake, "collection_keys", create=True, return_value=["KEY1", "KEY2"]))
        self.discover = self.enterContext(patch.object(auto.zotero_intake, "discover"))
        self.review = self.enterContext(patch.object(auto.local_review, "run_request", side_effect=self.engine))
        self.views = self.enterContext(patch.object(refresh_paper_views, "refresh_paper_views",
                                                   return_value={"status": "completed"}))
        self.connect = self.enterContext(patch.object(refresh_paper_connections, "refresh_connections",
                                                     return_value={"status": "completed", "related_count": 5}))
        self.row = dict(key="PAPER1", title="A detailed synthetic study", doi="10.1234/test",
                        authors=["Kim"], date="2026-12-13", status="ready", pdf_path=str(root/"a.pdf"),
                        collections=["scisci"],
                        item=dict(key="PAPER1", title="A detailed synthetic study", DOI="10.1234/test"))
        self.discover.return_value = [self.row]
        with auto.locked(self.folder):
            self.state = auto.initialize(self.folder)
        self.state["review"] = auto.provider()
        self.executions = 0

    def engine(self, request, *, execute):
        folder = Path(request["output_dir"])
        self.assertFalse(request["overwrite"])
        self.assertNotIn("max_cost_usd", request.get("budget", {}))
        self.assertEqual(request["provider"], "anthropic")
        self.assertEqual(request["credential_ref"], "credential:claude-subscription")
        self.assertEqual(request["model"], "claude-sonnet-5-5")
        if not execute:
            return {"status": "exists" if (folder/"index.html").exists() else "ready"}
        self.executions += 1
        stored = auto.read_state(self.folder)["jobs"]["PAPER1"]
        self.assertEqual(stored["state"], "reviewing")
        self.assertNotIn(request["reservation_token"], str(stored))
        for name in ("index.html", "review.md", "text.md"):
            (folder / name).write_text("test")
        (folder / "bibliography.json").write_text(json.dumps({
            "schema": "bibliography-sidecar-1", "zotero": request["item"]}))
        return {"status": "completed"}

    def cycle(self):
        auto.cycle(self.folder, self.papers, self.state)
        self.state = auto.read_state(self.folder)

    def test_baseline_and_waiting_do_not_review_then_register_once(self):
        self.row["status"] = "missing_pdf"
        self.cycle()
        self.assertIn("OLD1", self.discover.call_args.kwargs["exclude_keys"])
        self.assertEqual(self.state["jobs"]["PAPER1"]["state"], "missing_pdf")
        self.review.assert_not_called()
        self.row["status"] = "ready"
        self.cycle()
        self.cycle()
        self.assertEqual(self.executions, 1)
        entry, = json.loads(self.index.read_bytes())
        # An item from the "Science of Science" member collection belongs to
        # scisci first and to the ai4s+scisci union, not to the union alone.
        self.assertEqual(entry["topics"], ["scisci", self.topic])
        self.assertEqual(entry["primary_topic"], "scisci")
        self.assertEqual(entry["zotero_item_key"], "PAPER1")
        self.connect.assert_called_once_with(entry["slug"], views=False)
        self.views.assert_called_once_with(slugs=[entry["slug"]], papers_dir=self.papers)
        self.assertEqual(self.state["jobs"]["PAPER1"]["state"], "registered")
        self.assertEqual((self.folder / "state.json").stat().st_mode & 0o777, 0o600)

    def test_paper_topics_follow_member_collections(self):
        with patch.object(auto.config_loader, "get_intake_members", return_value=["ai4s", "scisci"]):
            self.assertEqual(auto.paper_topics("ai4s+scisci", ["scisci", "ai4s"]),
                             ["ai4s", "scisci", "ai4s+scisci"])
            self.assertEqual(auto.paper_topics("ai4s+scisci", ["ai4s"]), ["ai4s", "ai4s+scisci"])
            with self.assertRaises(ValueError):
                auto.paper_topics("ai4s+scisci", [])
        with patch.object(auto.config_loader, "get_intake_members", return_value=["humanoid"]):
            self.assertEqual(auto.paper_topics("humanoid", ["humanoid"]), ["humanoid"])

    def test_kg_failure_is_independently_retryable(self):
        self.views.side_effect = [{"status": "failed"}, {"status": "completed"}]
        self.cycle()
        self.assertEqual(self.state["jobs"]["PAPER1"]["state"], "kg_pending")
        self.discover.return_value = []
        self.cycle()
        self.assertEqual(self.executions, 1)
        self.assertEqual(self.views.call_count, 2)
        self.connect.assert_called_once()
        self.assertEqual(self.state["jobs"]["PAPER1"]["state"], "registered")

    def test_connection_failure_retries_connections_before_views(self):
        self.connect.side_effect = [RuntimeError("provider down"), {"status": "completed", "related_count": 3}]
        self.cycle()
        job = self.state["jobs"]["PAPER1"]
        self.assertEqual((job["state"], job["error"]), ("kg_pending", "connections: RuntimeError"))
        self.views.assert_not_called()
        self.discover.return_value = []
        self.cycle()
        self.assertEqual(self.executions, 1)
        self.assertEqual(self.connect.call_count, 2)
        self.views.assert_called_once()
        self.assertEqual(self.state["jobs"]["PAPER1"]["state"], "registered")
        self.assertNotIn("error", self.state["jobs"]["PAPER1"])

    def test_no_unapproved_processing_duplicate_or_scope_drift(self):
        self.state["review"] = None
        self.cycle()
        self.review.assert_not_called()
        self.state["review"] = auto.provider()
        self.index.write_text(json.dumps([dict(slug="002_Record", zotero_item_key="PAPER1",
                                               title=self.row["title"], doi=self.row["doi"])]))
        self.cycle()
        self.review.assert_not_called()
        self.assertEqual(self.state["jobs"]["PAPER1"]["state"], "duplicate")
        self.state["topic"] = "different"
        with self.assertRaises(ValueError):
            self.cycle()

    def test_interrupted_attempt_never_auto_charges_again(self):
        self.review.side_effect = [{"status":"ready"}, RuntimeError("interrupted")]
        with self.assertRaises(RuntimeError):
            self.cycle()
        self.cycle()
        self.assertEqual(self.state["jobs"]["PAPER1"]["state"], "uncertain")
        self.assertEqual(self.review.call_count, 2)
        self.assertFalse(list(self.papers.rglob(".corpus-reservation.json")))

    def test_recover_registered_bundle_no_second_review(self):
        with patch.object(auto, "_register", side_effect=OSError):
            with self.assertRaises(OSError):
                self.cycle()
        self.cycle()
        self.assertEqual(self.executions, 1)
        self.assertEqual(self.state["jobs"]["PAPER1"]["state"], "registered")

    def test_busy_and_credential_wait(self):
        self.review.side_effect = [{"status": "needs-login"}]
        self.cycle()
        self.assertEqual(self.state["jobs"]["PAPER1"]["state"], "needs-login")
        with auto.locked(self.folder), self.assertRaises(BlockingIOError), auto.locked(self.folder):
            self.fail()
        with self.assertRaises(ValueError):
            auto.initialize(self.folder)

    def test_cancel_contention_keeps_ownership_and_failed_review_on_hold(self):
        self.review.side_effect = [{"status": "ready"}, {"status": "failed"}]
        with patch.object(auto.corpus_store, "cancel", side_effect=auto.corpus_store.CorpusStoreBusyError("busy")):
            self.cycle()
            self.cycle()
        self.assertEqual(self.state["jobs"]["PAPER1"]["state"], "cancel_pending")
        self.cycle()
        self.assertEqual(self.state["jobs"]["PAPER1"]["state"], "review_failed")
        self.assertEqual(self.review.call_count, 2)
        self.assertFalse(list(self.papers.rglob(".corpus-reservation.json")))

    def test_registration_contention_counts_attempts(self):
        self.discover.return_value = [dict(self.row, key=f"KEY{i}", title=f"Title {i}", doi="")
                                      for i in range(5)]
        self.review.side_effect = lambda request, execute: {"status": "completed" if execute else "ready"}
        with patch.object(auto, "_register", side_effect=auto.corpus_store.CorpusStoreBusyError("busy")):
            self.cycle()
        self.assertEqual(sum(c.kwargs["execute"] for c in self.review.call_args_list), auto.MAX_PER_RUN)

    def test_busy_registration_preserves_completed_review(self):
        with patch.object(auto, "_register", side_effect=auto.corpus_store.CorpusStoreBusyError("busy")):
            self.cycle()
        self.assertEqual(self.state["jobs"]["PAPER1"]["state"], "reviewing")
        self.cycle()
        self.assertEqual(self.executions, 1)
        self.assertEqual(self.state["jobs"]["PAPER1"]["state"], "registered")


class SubscriptionReviewTests(unittest.TestCase):
    def test_preflight_requires_plan_even_with_api_credentials(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        pdf = root / "test.pdf"
        pdf.write_bytes(b"%PDF-1.7\nmock local-review fixture")
        request = dict(schema_version=1, feature="review", **auto.provider(), pdf_path=str(pdf),
                       output_dir=str(root / "042_Contract_Paper"), overwrite=False,
                       item=dict(key="ZOTERO42", title="Contract Paper", creators=[], date="2026",
                                 DOI="", abstractNote="", url="", publicationTitle=""))
        with (patch("lib.credentials.resolve_credential", return_value="unused") as api,
              patch("lib.claude_subscription.available", return_value=False) as login):
            result = auto.local_review.run_request(request, execute=True)
            self.assertEqual(result["status"], "needs-login", result)
            self.assertEqual(result["required_keys"], [])
            login.assert_called_once()
            self.assertFalse((root / "042_Contract_Paper").exists())
            budgeted = dict(request, budget={"max_cost_usd": 1})
            self.assertEqual(auto.local_review.run_request(budgeted, execute=False)["status"], "failed")
            api.assert_not_called()

    def test_both_generations_use_only_subscription_and_fail_closed(self):
        from lib import text_providers as providers, claude_subscription as cli
        schema = {"type": "object", "properties": {"x": {"type": "boolean"}}, "required": ["x"]}
        with (patch.object(providers, "_credential", side_effect=AssertionError) as api,
              patch.object(providers, "validate_review_payload", side_effect=lambda data: data),
              patch.object(cli, "generate", return_value={"x": True}) as generate):
            def call(capability):
                return providers.generate_structured(**auto.provider(), system="s", prompt="p",
                    schema=schema, capability=capability, max_output_tokens=100)

            for capability in ("review", "data_artifacts"):
                self.assertEqual(call(capability)["data"], {"x": True})
                self.assertEqual(generate.call_args.args[0], "claude-sonnet-5-5")
            generate.side_effect = cli.SubscriptionError("unavailable")
            with self.assertRaises(providers.TextProviderError):
                call("review")
            self.assertEqual(generate.call_count, 3)
            api.assert_not_called()
