"""Capability-level regression tests: temporary corpus and mocked external I/O."""
import io
import hashlib
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

PIPELINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PIPELINE))
import run_feature as runner


class FeatureRunnerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.papers = self.root / "docs/papers"
        self.paper = self.papers / "001_Evidence"
        self.topic = self.root / "docs/demo"
        self.paper.mkdir(parents=True)
        self.topic.mkdir(parents=True)
        self.entries = [{"slug": self.paper.name, "title": "Evidence", "topics": ["demo"],
                         "classifications": {"demo": {"primary_category": "Evidence"}}}]
        self.related_plan = {
            "status": "ready", "topics": ["demo"], "outputs": [],
            "steps": ["refresh_paper_connections"],
            "explanation": {"provider": "anthropic", "model": "claude-sonnet-5",
                            "transmission": "paper summaries for selected pairs and existing retrieval-backed incoming pairs",
                            "credential_ref": "credential:anthropic", "cost_class": "paid"},
        }
        (self.papers / "_papers_index.json").write_text(json.dumps(self.entries))
        (self.paper / "review.md").write_text("Existing review is preserved.")
        self.index = {"retrieval_mode": "bm25", "model": None, "quant": None, "dim": 0,
                      "source_fingerprint": hashlib.sha256(b"fixture").hexdigest(),
                      "source_file_count": 1, "built_at": 1,
                      "count": 1, "papers": {self.paper.name: {"title": "Evidence"}},
                      "chunks": [{"slug": self.paper.name, "section": "How", "text": "Measured evidence", "text_sha": hashlib.sha256(b"Measured evidence").hexdigest()}]}
        (self.topic / "_search_index.json").write_text(json.dumps(self.index))
        self.root_patch = patch.object(runner, "ROOT", self.root)
        self.root_patch.start()
        self.addCleanup(self.root_patch.stop)
        self.env_patch = patch.dict(os.environ, {}, clear=True)
        self.env_patch.start()
        self.addCleanup(self.env_patch.stop)

    def request(self, feature, **params):
        return {"schema_version": 1, "feature": feature, "params": params}

    def test_related_plan_is_read_only_and_declares_paid_anthropic_explanations(self):
        with patch("refresh_paper_connections.plan_connections",
                   return_value=self.related_plan) as plan, \
             patch("refresh_paper_connections.refresh_connections") as execute, \
             patch.object(runner.importlib.util, "find_spec", return_value=SimpleNamespace()), \
             patch.object(runner, "_credential", return_value="sentinel-secret") as credential, \
             patch.object(runner, "_child") as child:
            result = runner.run_request(self.request("related-papers", slug=self.paper.name))
        self.assertEqual(result["status"], "ready", result)
        self.assertEqual(result["provider"], "anthropic")
        self.assertEqual(result["model"], "claude-sonnet-5")
        self.assertEqual(result["cost"], {"status": "unknown", "cost_class": "paid"})
        self.assertIn("Anthropic", result["transmission"])
        # Explanations compare the two papers' summaries, never their original text.
        self.assertIn("summaries (title, classification, review essence, originality summary) of both selected papers",
                      result["transmission"])
        self.assertEqual(result["steps"], ["refresh_paper_connections", "explain_related_papers"])
        self.assertEqual(result["explanation"], self.related_plan["explanation"])
        self.assertNotIn("sentinel-secret", json.dumps(result))
        credential.assert_called_once_with("anthropic", None)
        plan.assert_called_once_with(self.paper.name)
        execute.assert_not_called()
        child.assert_not_called()

    def test_related_rejects_other_providers_and_mismatched_references_before_planning(self):
        request = self.request("related-papers", slug=self.paper.name)
        with patch("refresh_paper_connections.plan_connections") as plan, \
             patch("refresh_paper_connections.refresh_connections") as execute, \
             patch.object(runner, "_credential", side_effect=AssertionError("no credential")) as credential:
            for fields in (
                {"provider": "google"},
                {"provider": "openai"},
                {"provider": "local"},
                {"provider": "google", "credential_ref": "credential:anthropic"},
                {"provider": "anthropic", "credential_ref": "credential:openai"},
                {"credential_ref": "credential:google"},
            ):
                with self.subTest(fields=fields):
                    result = runner.run_request(request | fields, execute=True)
                    self.assertEqual(result["status"], "failed", result)
        plan.assert_not_called()
        execute.assert_not_called()
        credential.assert_not_called()

    def test_related_accepts_anthropic_and_its_reference_with_the_same_default(self):
        request = self.request("related-papers", slug=self.paper.name)
        for fields in (
            {"provider": "anthropic"},
            {"credential_ref": "credential:anthropic"},
            {"provider": "anthropic", "credential_ref": "credential:anthropic"},
        ):
            with self.subTest(fields=fields), \
                 patch("refresh_paper_connections.plan_connections", return_value=self.related_plan), \
                 patch("refresh_paper_connections.refresh_connections") as execute, \
                 patch.object(runner.importlib.util, "find_spec", return_value=SimpleNamespace()), \
                 patch.object(runner, "_credential", return_value="test") as credential:
                result = runner.run_request(request | fields)
            self.assertEqual(result["status"], "ready", result)
            self.assertEqual(result["provider"], "anthropic")
            self.assertEqual(result["model"], "claude-sonnet-5")
            credential.assert_called_once_with("anthropic", fields.get("credential_ref"))
            execute.assert_not_called()

    def test_related_missing_key_blocks_before_execution(self):
        with patch("refresh_paper_connections.plan_connections", return_value=self.related_plan), \
             patch("refresh_paper_connections.refresh_connections") as execute, \
             patch.object(runner.importlib.util, "find_spec", return_value=SimpleNamespace()), \
             patch.object(runner, "_credential", side_effect=runner.FeatureBlocked("needs-key", "Anthropic credential unavailable")) as credential:
            result = runner.run_request(self.request("related-papers", slug=self.paper.name), execute=True)
        self.assertEqual(result["status"], "needs-key", result)
        credential.assert_called_once_with("anthropic", None)
        execute.assert_not_called()

    def test_related_missing_anthropic_sdk_blocks_before_execution(self):
        with patch("refresh_paper_connections.plan_connections", return_value=self.related_plan), \
             patch("refresh_paper_connections.refresh_connections") as execute, \
             patch.object(runner.importlib.util, "find_spec", return_value=None) as runtime, \
             patch.object(runner, "_credential") as credential:
            result = runner.run_request(self.request("related-papers", slug=self.paper.name), execute=True)
        self.assertEqual(result["status"], "needs-runtime", result)
        runtime.assert_called_once_with("anthropic")
        credential.assert_not_called()
        execute.assert_not_called()

    def test_related_execution_delegates_without_outer_lock_or_unrequested_steps(self):
        request = self.request("related-papers", slug=self.paper.name)
        request.update(provider="anthropic", credential_ref="credential:anthropic")
        with patch("refresh_paper_connections.plan_connections", return_value=self.related_plan), \
             patch("refresh_paper_connections.refresh_connections",
                   return_value={"outputs": ["index.html"], "related_count": 5}) as execute, \
             patch("lib.corpus_store.corpus_operation_lock", side_effect=AssertionError("nested lock")), \
             patch.object(runner.importlib.util, "find_spec", return_value=SimpleNamespace()), \
             patch.object(runner, "_credential", return_value="test") as credential, \
             patch.object(runner, "_child") as child:
            result = runner.run_request(request, execute=True)
        self.assertEqual(result["status"], "completed", result)
        self.assertEqual(result["related_count"], 5)
        self.assertEqual(result["provider"], "anthropic")
        self.assertEqual(result["model"], "claude-sonnet-5")
        self.assertEqual(result["cost"], {"status": "unknown", "cost_class": "paid"})
        credential.assert_called_once_with("anthropic", "credential:anthropic")
        execute.assert_called_once_with(self.paper.name, views=True)
        child.assert_not_called()

    def test_related_on_the_claude_subscription_reads_no_api_key(self):
        from lib import relation_explanations
        self.addCleanup(relation_explanations.use_credential, None)
        request = self.request("related-papers", slug=self.paper.name)
        request.update(provider="anthropic", credential_ref="credential:claude-subscription")
        seen = []

        def connect(slug, views):
            seen.append(relation_explanations.selection())
            return {"outputs": ["index.html"], "related_count": 3}
        with patch("refresh_paper_connections.plan_connections",
                   side_effect=lambda slug: {**self.related_plan,
                                             "explanation": relation_explanations.selection()}), \
             patch("refresh_paper_connections.refresh_connections", side_effect=connect), \
             patch("lib.claude_subscription.available", return_value=True), \
             patch.object(runner, "_credential") as credential:
            result = runner.run_request(request, execute=True)
        self.assertEqual(result["status"], "completed", result)
        self.assertEqual(result["model"], "claude-sonnet-5-5")
        self.assertEqual(result["cost"], {"status": "subscription", "cost_class": "subscription"})
        self.assertEqual(seen[0]["credential_ref"], "credential:claude-subscription")
        credential.assert_not_called()
        with patch("refresh_paper_connections.plan_connections", return_value=self.related_plan), \
             patch("lib.claude_subscription.available", return_value=False):
            self.assertEqual(runner.run_request(request)["status"], "needs-login")
        # The subscription is Anthropic-only and not a credential for other features.
        other = self.request("related-papers", slug=self.paper.name) | {
            "provider": "openai", "credential_ref": "credential:claude-subscription"}
        self.assertEqual(runner.run_request(other)["status"], "failed")

    def test_related_invalid_paths_and_unsupported_controls_block_before_planning(self):
        request = self.request("related-papers", slug=self.paper.name)
        invalid = [
            request | {"params": {"slug": "../escape"}},
            request | {"params": {"slug": self.paper.name, "max_cost_usd": -1}},
            request | {"budget": {"max_cost_usd": float("nan")}},
            request | {"budget": {"max_cost_usd": float("inf")}},
            request | {"budget": {"max_cost_usd": True}},
            request | {"budget": {"max_cost_usd": -1}},
            request | {"budget": {}},
            request | {"budget": {"input_per_million_usd": 1}},
            request | {"budget": {"output_per_million_usd": 1}},
            request | {"budget": {"max_output_tokens": 100}},
        ]
        with patch("refresh_paper_connections.plan_connections") as plan, \
             patch("refresh_paper_connections.refresh_connections") as execute, \
             patch.object(runner, "_credential") as credential:
            for payload in invalid:
                self.assertEqual(runner.run_request(payload, execute=True)["status"], "failed", payload)
        plan.assert_not_called()
        credential.assert_not_called()
        execute.assert_not_called()

    def test_related_monetary_caps_fail_closed_without_invented_pricing(self):
        request = self.request("related-papers", slug=self.paper.name)
        budgets = [
            {"max_cost_usd": 0},
            {"max_cost_usd": .1},
            {"max_cost_usd": 10, "input_per_million_usd": 0,
             "output_per_million_usd": 0, "max_output_tokens": 100},
            {"max_cost_usd": 10, "input_per_million_usd": 3,
             "output_per_million_usd": 15, "max_output_tokens": 100},
        ]
        with patch("refresh_paper_connections.plan_connections") as plan, \
             patch("refresh_paper_connections.refresh_connections") as execute, \
             patch.object(runner, "_credential") as credential:
            for budget in budgets:
                for execute_request in (False, True):
                    with self.subTest(budget=budget, execute=execute_request):
                        result = runner.run_request(request | {"budget": budget}, execute=execute_request)
                        self.assertEqual(result["status"], "budget-unavailable", result)
        plan.assert_not_called()
        credential.assert_not_called()
        execute.assert_not_called()

    def test_related_failures_are_not_reported_as_successful_zero_results(self):
        request = self.request("related-papers", slug=self.paper.name)
        with patch("refresh_paper_connections.plan_connections", side_effect=ValueError("missing corpus")):
            self.assertEqual(runner.run_request(request)["status"], "insufficient-data")
        with patch("refresh_paper_connections.plan_connections", return_value=self.related_plan), \
             patch("refresh_paper_connections.refresh_connections", side_effect=RuntimeError("private value")), \
             patch.object(runner.importlib.util, "find_spec", return_value=SimpleNamespace()), \
             patch.object(runner, "_credential", return_value="test"):
            result = runner.run_request(request, execute=True)
        self.assertEqual(result["status"], "failed")
        self.assertNotIn("private value", json.dumps(result))
        self.assertNotIn("related_count", result)

    def test_registry_has_real_labels_schemas_and_all_module_groups(self):
        features = runner._registry()
        self.assertEqual({f["group"] for f in features}, {f"M{i}" for i in range(9)})
        self.assertEqual(len(features), len({f["id"] for f in features}))
        self.assertTrue(all(f["label_ko"] and f["label_en"] and f["params_schema"] for f in features))
        by_id = {f["id"]: f for f in features}
        self.assertEqual(by_id["review"]["group"], "M1")
        self.assertEqual(by_id["related-papers"]["params_schema"]["properties"], {
            "slug": {"type": "string", "minLength": 1},
            "defer_views": {"type": "boolean", "description": "publish connections and paper pages "
                            "only; topic views follow in one batch refresh"},
        })
        self.assertEqual(by_id["related-papers"]["supported_providers"], ["anthropic"])
        self.assertEqual(by_id["related-papers"]["required_capabilities"], ["text.structured"])
        self.assertIn("anthropic", by_id["related-papers"]["runtime"])
        self.assertEqual(by_id["related-papers"]["credential"]["role"], "personal")
        self.assertEqual(by_id["related-papers"]["credential"]["cost_class"], "paid")
        self.assertIn("Anthropic", by_id["related-papers"]["credential"]["transmission"])
        self.assertIn("summaries (title, classification, review essence, originality summary) of both selected papers",
                      by_id["related-papers"]["credential"]["transmission"])
        self.assertEqual(by_id["extract"]["group"], "M0")
        self.assertNotEqual(by_id["timeline-text"]["credential"]["cost_class"], "local")

    def test_keyless_keyword_plan_does_not_lookup_credentials_or_execute(self):
        before = (self.topic / "_search_index.json").read_bytes()
        with patch.object(runner, "_credential", side_effect=AssertionError("key lookup")), patch.object(runner.subprocess, "run") as command:
            result = runner.run_request(self.request("keyword-search", topic="demo", query="evidence"))
        self.assertEqual(result["status"], "ready", result)
        command.assert_not_called()
        self.assertEqual(before, (self.topic / "_search_index.json").read_bytes())

    def test_semantic_sparse_mismatch_blocks_before_key_lookup(self):
        with patch.object(runner, "_credential", side_effect=AssertionError("key lookup")) as key:
            result = runner.run_request(self.request("semantic-search", topic="demo", query="evidence"))
        self.assertEqual(result["status"], "insufficient-data", result)
        key.assert_not_called()

    def test_no_match_query_returns_real_empty_result_without_llm(self):
        completed = SimpleNamespace(returncode=0, stdout=json.dumps({"results": [], "mode": "bm25"}))
        with patch.object(runner, "_child", return_value=completed) as child:
            result = runner.run_request(self.request("keyword-search", topic="demo", query="unmatched"), execute=True)
        self.assertEqual(result["status"], "completed", result)
        self.assertEqual(result["retrieval"]["results"], [])
        self.assertIn("--json", child.call_args.args[0])
        self.assertEqual(child.call_args.kwargs["credentials"], [])

    def test_search_build_is_explicit_and_mode_is_preserved(self):
        with patch.object(runner, "_child", return_value=SimpleNamespace(returncode=0)) as child:
            result = runner.run_request(self.request("keyword-search", topic="demo", operation="build"), execute=True)
        self.assertEqual(result["status"], "completed", result)
        args = child.call_args.args[0]
        self.assertEqual(args[args.index("--mode") + 1], "bm25")
        self.assertTrue(args[0].endswith("build_search_index.py"))

    def test_unknown_fields_boolean_version_and_traversal_fail_closed(self):
        good = self.request("keyword-search", topic="demo", query="evidence")
        bad = [good | {"schema_version": True}, good | {"api_key": "never-store"},
               self.request("keyword-search", topic="../private", query="x"),
               self.request("keyword-search", topic="demo", query="x", shell="bad"),
               self.request("keyword-search", topic="demo", query="x", top_k=True)]
        with patch.object(runner, "_child") as child:
            for request in bad:
                self.assertEqual(runner.run_request(request, execute=True)["status"], "failed")
        child.assert_not_called()

    def test_text_budget_is_delegated_before_provider_call(self):
        import text_task
        request = self.request("summary", sources=[{"id": "a", "title": "A", "text": "Evidence is limited."}])
        request.update(provider="anthropic", budget={"max_cost_usd": 0, "input_per_million_usd": 1,
                                                 "output_per_million_usd": 1, "max_output_tokens": 20})
        with patch.object(text_task, "generate_structured") as call, patch("lib.credentials.credential_status", return_value={"configured": False, "reference": "credential:anthropic"}):
            result = runner.run_request(request, execute=True)
        self.assertEqual(result["status"], "budget-exceeded", result)
        call.assert_not_called()

    def test_text_missing_key_is_not_reported_ready(self):
        request = self.request("summary", sources=[{"id": "a", "title": "A", "text": "Evidence is limited."}])
        request["provider"] = "openai"
        with patch("lib.credentials.credential_status", return_value={"configured": False, "reference": "credential:openai"}):
            self.assertEqual(runner.run_request(request)["status"], "needs-key")

    def test_nested_review_provider_conflict_fails_before_dispatch(self):
        request = self.request("review", request={"provider": "openai"})
        request["provider"] = "anthropic"
        self.assertEqual(runner.run_request(request)["status"], "failed")

    def test_unpriced_audio_budget_never_invents_a_bound(self):
        request = self.request("audio", slug=self.paper.name)
        request["budget"] = {"max_cost_usd": 10, "input_per_million_usd": 1, "output_per_million_usd": 1}
        with patch.object(runner, "_execute") as execute:
            result = runner.run_request(request, execute=True)
        self.assertEqual(result["status"], "budget-unavailable")
        execute.assert_not_called()

    def test_email_failure_preserves_mp3_and_does_not_generate_audio(self):
        path = self.root / "audio.mp3"
        path.write_bytes(b"MP3-original")
        request = self.request("email", file_path=str(path), recipient="to@example.test", sender="from@example.test")
        with patch.object(runner, "_credential", return_value="sentinel-secret"), patch.object(runner.urllib.request, "urlopen", side_effect=OSError("sentinel-secret")):
            result = runner.run_request(request, execute=True)
        self.assertEqual(result["status"], "failed")
        self.assertNotIn("sentinel-secret", json.dumps(result))
        self.assertEqual(path.read_bytes(), b"MP3-original")

    def test_invalid_email_address_stops_before_credential_lookup(self):
        path = self.root / "audio.mp3"
        path.write_bytes(b"MP3")
        with patch.object(runner, "_credential") as key:
            result = runner.run_request(self.request("email", file_path=str(path), recipient="bad\nrecipient", sender="from@example.test"))
        self.assertEqual(result["status"], "failed")
        key.assert_not_called()

    def test_publication_requires_explicit_confirmation_even_with_keys(self):
        with patch.object(runner, "_child") as child:
            result = runner.run_request(self.request("publish", topic="demo", confirm=False), execute=True)
        self.assertEqual(result["status"], "blocked")
        child.assert_not_called()

    def test_publish_plan_rejects_private_topics_before_credentials(self):
        (self.root / "docs/.assetsignore").write_text("demo/\n")
        (self.topic / "index.html").write_text("local")
        with patch.object(runner, "_credential") as credential, patch.object(runner, "_child") as child:
            result = runner.run_request(self.request("publish", topic="demo", confirm=True), execute=True)
        self.assertEqual(result["status"], "blocked", result)
        child.assert_not_called()
        credential.assert_not_called()

    def test_publish_plan_and_command_share_the_public_scope(self):
        (self.topic / "index.html").write_text("public")
        with patch("prepare_deploy._discover_deployable_topics", return_value=["demo", "other"]), \
             patch("lib.public_assets.plan_assets", return_value=["demo/index.html", "other/index.html"]), \
             patch.object(runner.shutil, "which", return_value="runtime"), \
             patch.object(runner, "_credential"), patch.object(runner, "_child") as child:
            request = self.request("publish", topic="demo", confirm=True)
            plan = runner.run_request(request)
            child.assert_not_called()
            result = runner.run_request(request, execute=True)
        self.assertEqual(result["status"], "completed", result)
        self.assertEqual(plan["public_topics"], ["demo", "other"])
        argv = child.call_args.args[0]
        self.assertEqual(argv[argv.index("--topics")+1:argv.index("--push")], plan["public_topics"])

    def test_metrics_cli_uses_selected_slugs_not_nonexistent_topic_option(self):
        with patch.object(runner, "_child", return_value=SimpleNamespace(returncode=0)) as child:
            result = runner.run_request(self.request("metrics", topic="demo"), execute=True)
        self.assertEqual(result["status"], "completed", result)
        args = child.call_args.args[0]
        self.assertIn("--slugs", args)
        self.assertNotIn("--topic", args)
        self.assertIn(self.paper.name, args)

    def test_offline_bibliography_update_excludes_email_and_remote_zotero(self):
        with patch.object(runner, "_child", return_value=SimpleNamespace(returncode=0)) as child:
            result = runner.run_request(self.request("bibliography-update", topic="demo"), execute=True)
        self.assertEqual(result["status"], "completed", result)
        calls = [c.args[0] for c in child.call_args_list]
        self.assertIn("--offline", calls[0])
        self.assertIn("--skip-zotero", calls[0])
        self.assertTrue(all("--no-email" in call for call in calls))
        self.assertIn("--backfill-author-institutions", calls[1])
        self.assertIn("--finalize", calls[2])

    def test_extraction_never_uses_google_and_publishes_real_files(self):
        import run_update_force as engine
        pdf = self.root / "source.pdf"
        pdf.write_bytes(b"%PDF-1.4\nfixture")
        output = self.root / "extracted"
        def extract(_pdf, directory):
            (Path(directory) / "text.md").write_text("Extracted local evidence.")
            return True
        def figures(_pdf, directory, **kwargs):
            self.assertFalse(kwargs["validate_with_gemini"])
            (Path(directory) / "figures").mkdir()
            return []
        with patch.object(engine, "extract_text", side_effect=extract), patch.object(engine, "extract_figures", side_effect=figures), patch.object(runner, "_credential", side_effect=AssertionError("credentials")):
            result = runner.run_request(self.request("extract", pdf_path=str(pdf), output_dir=str(output)), execute=True)
        self.assertEqual(result["status"], "completed", result)
        self.assertEqual((output / "text.md").read_text(), "Extracted local evidence.")

    def test_existing_review_directory_cannot_be_used_as_extraction_output(self):
        pdf = self.root / "source.pdf"
        pdf.write_bytes(b"%PDF-1.4\nfixture")
        before = (self.paper / "review.md").read_bytes()
        result = runner.run_request(self.request("extract", pdf_path=str(pdf), output_dir=str(self.paper)), execute=True)
        self.assertEqual(result["status"], "failed")
        self.assertEqual((self.paper / "review.md").read_bytes(), before)

    def test_cli_reads_request_file_and_uses_nonzero_blocked_exit(self):
        path = self.root / "request.json"
        path.write_text(json.dumps(self.request("publish", topic="demo", confirm=False)))
        stdout = io.StringIO()
        with redirect_stdout(stdout):
            code = runner.main(["--request", str(path), "--execute"])
        self.assertEqual(code, 2)
        self.assertEqual(json.loads(stdout.getvalue())["status"], "blocked")

    def test_api_and_cli_share_the_same_readonly_plan(self):
        import api
        request = self.request("keyword-search", topic="demo", query="evidence")
        self.assertEqual(api.feature(request), runner.run_request(request))


if __name__ == "__main__":
    unittest.main()
