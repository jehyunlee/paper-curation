"""Provider-parameter and Codex isolation checks; all inference is replaced."""
from __future__ import annotations

import json
import os
import tempfile
import threading
import types as simpletypes
import unittest
import warnings
from pathlib import Path
from unittest.mock import Mock, patch

from kg import chat_models as models


class AdapterTests(unittest.TestCase):
    def setUp(self):
        models._pipeline()

    def request(self, provider, effort="low", tokens=4096):
        return {"provider": provider, "model": models.MODELS.get(provider, "test-codex"),
                "params": {"sources": [{"id": "G1", "title": "Facts", "text": "One paper."}], "question": "How many?"},
                "settings": {"effort": effort, "max_output_tokens": tokens}}

    def reply(self):
        return {"status": "completed", "claims": [{"text": "One paper.", "source_id": "G1", "quote": "One paper."}]}

    def test_settings_expose_real_knobs_and_known_price_bounds(self):
        codex = models.settings("codex", codex_levels=["low", "high"], codex_default="high")
        self.assertFalse(codex["max_output_tokens"]["supported"])
        self.assertIsNone(codex["max_output_tokens"]["default"])
        self.assertEqual(codex["effort"]["default"], "high")
        self.assertIn("xhigh", [x["id"] for x in models.settings("google")["effort"]["options"]])
        self.assertEqual(models.VERIFIED_RATES["anthropic"][:2], (2.0, 10.0))
        self.assertEqual(models.VERIFIED_RATES["google"][:2], (3.0, 15.0))
        models._check_cost("google", "small", "source", 4096)
        with self.assertRaises(models.ModelError):
            models._check_cost("google", "x" * 1_000_000, "source", 16384)

    def test_claude_uses_adaptive_effort_and_actual_output_cap_without_retries(self):
        import anthropic
        import lib.credentials
        response = simpletypes.SimpleNamespace(stop_reason="end_turn", content=[
            simpletypes.SimpleNamespace(type="thinking", thinking="not returned"),
            simpletypes.SimpleNamespace(type="text", text=json.dumps(self.reply()))])
        stream = Mock()
        stream.__enter__ = Mock(return_value=stream)
        stream.__exit__ = Mock(return_value=False)
        stream.get_final_message.return_value = response
        client = Mock()
        client.messages.stream.return_value = stream
        with patch.object(anthropic, "Anthropic", return_value=client) as factory, \
                patch.object(anthropic, "transform_schema", side_effect=lambda value: value), \
                patch.object(lib.credentials, "resolve_credential", return_value="test-secret"):
            result = models._anthropic(self.request("anthropic", effort="xhigh", tokens=8192), "system", "user", {"type": "object"})
        self.assertEqual(result, self.reply())
        self.assertEqual(factory.call_args.kwargs["max_retries"], 0)
        arguments = client.messages.stream.call_args.kwargs
        self.assertEqual(arguments["max_tokens"], 8192)
        self.assertEqual(arguments["thinking"], {"type": "adaptive"})
        self.assertEqual(arguments["output_config"]["effort"], "xhigh")
        self.assertNotIn("test-secret", json.dumps(result))

    def test_gemini_sdk_serializes_xhigh_and_actual_cap_without_thinking_budget(self):
        from google import genai
        import lib.credentials
        client = Mock()
        client.models.generate_content.return_value = simpletypes.SimpleNamespace(candidates=[], text=json.dumps(self.reply()))
        with patch.object(genai, "Client", return_value=client), \
                patch.object(lib.credentials, "resolve_credential", return_value="test-secret"), \
                warnings.catch_warnings():
            warnings.simplefilter("ignore")
            result = models._google(self.request("google", effort="xhigh", tokens=6144), "system", "user", {"type": "object"})
        self.assertEqual(result, self.reply())
        arguments = client.models.generate_content.call_args.kwargs
        configuration = arguments["config"].model_dump(exclude_none=True, mode="json")
        self.assertEqual(configuration["max_output_tokens"], 6144)
        self.assertEqual(configuration["thinking_config"]["thinking_level"], "XHIGH")
        self.assertNotIn("thinking_budget", configuration["thinking_config"])
        self.assertFalse(configuration["thinking_config"]["include_thoughts"])

    def test_codex_login_finds_node_beside_cli_with_a_minimal_launcher_path(self):
        info = {"executable": "/test/fnm/bin/codex", "model": "gpt-test", "levels": ["low"], "effort": "low"}
        with patch.dict(os.environ, {"PATH": "/usr/bin:/bin", "OPENAI_API_KEY": "unused"}), \
                patch.object(models, "LABELS", {"codex": models.LABELS["codex"]}), \
                patch.object(models, "codex_configuration", return_value=info), \
                patch.object(models.subprocess, "run", return_value=simpletypes.SimpleNamespace(returncode=0)) as run:
            provider, = models.configuration()["providers"]
            self.assertTrue(provider["available"])
            self.assertEqual(run.call_args.args[0], [info["executable"], "login", "status"])
            self.assertEqual(run.call_args.kwargs["env"]["PATH"], "/test/fnm/bin:/usr/bin:/bin")
            self.assertNotIn("OPENAI_API_KEY", run.call_args.kwargs["env"])
            self.assertEqual(os.environ["PATH"], "/usr/bin:/bin")
            run.return_value.returncode = 127
            unavailable, = models.configuration()["providers"]
            self.assertFalse(unavailable["available"])
            self.assertIn("Node.js", unavailable["reason"])

    def test_waiting_for_local_keychain_does_not_hide_other_providers(self):
        import lib.credentials
        import lib.local_llm
        release = threading.Event()
        started = threading.Event()

        def delayed_lookup(**kwargs):
            started.set()
            release.wait(3)
            return {"model": "local-test"}

        with patch.object(models, "LABELS", {"local": "Qwen", "google": "Gemini"}), \
                patch.object(lib.credentials, "credential_status", return_value={"configured": True}), \
                patch.object(lib.local_llm, "model_info", side_effect=delayed_lookup) as lookup:
            try:
                catalog = models.configuration(timeout=0.2)
                self.assertTrue(started.is_set())
                self.assertEqual(catalog["default_provider"], "local")
                self.assertTrue(catalog["available"])
                local, google = catalog["providers"]
                self.assertFalse(local["available"])
                self.assertIn("지연", local["reason"])
                self.assertTrue(google["available"])
                models.configuration(timeout=0.2)
                lookup.assert_called_once()
            finally:
                release.set()
            self.assertTrue(models.configuration()["providers"][0]["available"])
            self.assertFalse(local["available"], "a late result must not mutate an already published catalog")

    def test_codex_gets_isolated_auth_home_no_host_tools_and_stdin_prompt(self):
        with tempfile.TemporaryDirectory() as temporary:
            host = Path(temporary)
            (host / "auth.json").write_text('{"auth":"test-secret"}')
            (host / "models_cache.json").write_text('{"models":[]}')
            (host / "AGENTS.md").write_text("host instructions must not copy")
            (host / "config.toml").write_text("host config must not copy")
            info = {"home": host, "executable": "/test/bin/codex", "model": "test-codex", "levels": ["low", "high"], "effort": "low"}
            captured = {}

            def fake_run(argv, **kwargs):
                captured.update({"argv": argv, **kwargs})
                home = Path(kwargs["env"]["CODEX_HOME"])
                self.assertNotEqual(home, host)
                self.assertEqual({path.name for path in home.iterdir()}, {"auth.json", "models_cache.json"})
                self.assertEqual((home / "auth.json").stat().st_mode & 0o777, 0o600)
                self.assertNotIn("OPENAI_API_KEY", kwargs["env"])
                self.assertNotIn("ANTHROPIC_API_KEY", kwargs["env"])
                self.assertEqual(kwargs["env"]["PATH"].split(os.pathsep)[0], "/test/bin")
                self.assertEqual(argv[-1], "-")
                self.assertNotIn("source sentinel", " ".join(argv))
                output = Path(argv[argv.index("--output-last-message") + 1])
                output.write_text(json.dumps(self.reply()))
                return simpletypes.SimpleNamespace(returncode=0)

            with patch.object(models, "codex_configuration", return_value=info), \
                    patch.object(models.subprocess, "run", side_effect=fake_run), \
                    patch.dict(os.environ, {"OPENAI_API_KEY": "private", "ANTHROPIC_API_KEY": "private"}):
                result = models._codex(self.request("codex", tokens=None), "system", "source sentinel", {"type": "object"})
            self.assertEqual(result, self.reply())
            argv = captured["argv"]
            for required in ("--ignore-user-config", "--ignore-rules", "--ephemeral", "read-only", "shell_tool", "unified_exec", "apps", "plugins", "hooks", "code_mode_host", "skip_host_skill_discovery"):
                self.assertIn(required, argv)
            self.assertIn('web_search="disabled"', argv)
            self.assertIn("project_doc_max_bytes=0", argv)
            self.assertIn("tools.update_plan.enabled=false", argv)
            self.assertIn("tools.experimental_request_user_input.enabled=false", argv)
            self.assertIn("js_repl", argv)
            self.assertIn("memories", argv)
            self.assertFalse(Path(captured["cwd"]).exists(), "private temporary auth and answer must be removed")
            self.assertEqual((host / "auth.json").read_text(), '{"auth":"test-secret"}')

    def test_codex_does_not_fake_max_tokens_or_accept_a_changed_model(self):
        info = {"model": "test-codex", "levels": ["low"]}
        with patch.object(models, "codex_configuration", return_value=info):
            with self.assertRaises(models.ModelError):
                models._codex(self.request("codex", tokens=4096), "", "", {})
            changed = self.request("codex", tokens=None)
            changed["model"] = "other-model"
            with self.assertRaises(models.ModelError):
                models._codex(changed, "", "", {})

    def test_invalid_evidence_is_rejected_without_another_provider_call(self):
        bad = {"status": "completed", "claims": [{"text": "Invented", "source_id": "G999", "quote": "Invented"}]}
        with patch.object(models, "_anthropic", return_value=bad) as selected, \
                patch.object(models, "_google") as other:
            with self.assertRaises(models.ModelError):
                models.execute(self.request("anthropic"))
        selected.assert_called_once()
        other.assert_not_called()

    def test_auto_limits_depend_on_actual_question_not_prompt(self):
        for provider in ("codex", "google", "anthropic"):
            spec = models.settings(provider)["max_output_tokens"]
            self.assertFalse(spec["supported"])
            self.assertTrue(spec["automatic"])
        self.assertTrue(models.settings("local")["max_output_tokens"]["supported"])
        self.assertEqual(models.initial_tokens("이 논문은 언제 나왔나?"), 4096)
        self.assertEqual(models.initial_tokens("두 연구의 관계는?", pair=True), 8192)
        self.assertEqual(models.initial_tokens("A와 B의 차이점"), 8192)
        self.assertEqual(models.initial_tokens("연구 현황", survey=True), 16384)
        self.assertEqual(models.initial_tokens("1,000단어로 정리"), 16384)
        self.assertEqual(models.initial_tokens("8,000자로 분석"), 32768)
        self.assertEqual(models.initial_tokens("관계는?", pair=True, effort="high"), 16384)

    def test_anthropic_length_stop_replaces_incomplete_json(self):
        import anthropic
        import lib.credentials
        responses = [simpletypes.SimpleNamespace(stop_reason="max_tokens", content=[]),
                     simpletypes.SimpleNamespace(stop_reason="end_turn", content=[
                         simpletypes.SimpleNamespace(type="text", text=json.dumps(self.reply()))])]
        stream = Mock()
        stream.__enter__ = Mock(return_value=stream)
        stream.__exit__ = Mock(return_value=False)
        stream.get_final_message.side_effect = responses
        client = Mock()
        client.messages.stream.return_value = stream
        req = dict(self.request("anthropic", tokens=None), output_target=8192)
        with patch.object(anthropic, "Anthropic", return_value=client), \
                patch.object(anthropic, "transform_schema", side_effect=lambda schema:schema), \
                patch.object(lib.credentials, "resolve_credential", return_value="mock"):
            result = models.execute(req)
        self.assertEqual([c.kwargs["max_tokens"] for c in client.messages.stream.call_args_list],[8192,16384])
        self.assertEqual(result["generation"], {"calls": 2, "sections": 1, "max_output_tokens": 16384})
        self.assertEqual(result["data"]["claims"], self.reply()["claims"])
        self.assertIsNone(req["settings"]["max_output_tokens"])

    def test_google_max_tokens_and_length_grow_then_stop(self):
        from google import genai
        import lib.credentials
        client = Mock()
        client.models.generate_content.side_effect = [
            simpletypes.SimpleNamespace(candidates=[simpletypes.SimpleNamespace(finish_reason=reason)])
            for reason in ("FinishReason.MAX_TOKENS","LENGTH","MAX_TOKENS","MAX_TOKENS")]
        with patch.object(genai, "Client", return_value=client), \
                patch.object(lib.credentials, "resolve_credential", return_value="mock"), warnings.catch_warnings():
            warnings.simplefilter("ignore")
            with self.assertRaises(models.OutputLimit):
                models.execute(self.request("google", tokens=None))
        self.assertEqual([c.kwargs["config"].max_output_tokens for c in client.models.generate_content.call_args_list],
                         [4096,8192,16384,32768])

    def test_budget_includes_all_attempts_and_declines_before_next_charge(self):
        req = dict(self.request("google", tokens=None), output_target=16384)
        # Either request fits alone. Their combined bound exceeds the per-question cap.
        req["params"]["question"] = "x"*220000
        with patch.object(models, "_google", side_effect=models.OutputLimit("limit")) as generate:
            with self.assertRaisesRegex(models.ModelError,"누적 예상 비용"):
                models.execute(req)
            generate.assert_called_once()

    def test_no_followup_call_after_time_limit(self):
        with patch.object(models, "time") as clock, \
                patch.object(models, "_google", side_effect=models.OutputLimit("limit")) as generate:
            clock.monotonic.side_effect = [0, 0, 871]
            with self.assertRaisesRegex(models.ModelError, "시간"):
                models.execute(self.request("google", tokens=None))
            generate.assert_called_once()

    def test_other_errors_never_expand_or_switch_models(self):
        for failure in (models.ModelError("auth"), TimeoutError(), ValueError(), {"invalid":"reply"}):
            with self.subTest(failure=failure), patch.object(models, "_google", side_effect=[failure]) as generate, \
                    patch.object(models, "_anthropic") as other:
                with self.assertRaises(models.ModelError):
                    models.execute(self.request("google", tokens=None))
                generate.assert_called_once()
                other.assert_not_called()
        with patch.object(models, "_local", side_effect=models.OutputLimit("local")) as generate:
            with self.assertRaises(models.OutputLimit):
                models.execute(self.request("local"))
            generate.assert_called_once()

    def test_codex_long_and_unexpected_eof_use_two_checked_parts(self):
        first, second = self.reply(), self.reply()
        second["claims"][0]["text"] = "Conclusion."
        def eof():
            return models._parse_json('{"status":"completed","claims":[{"text":"'+"x"*5000, codex=True)
        with self.assertRaises(models.OutputLimit):
            eof()
        with self.assertRaises(models.ModelError) as caught:
            models._parse_json('{"claims":[!'+ 'x'*5000, codex=True)
        self.assertNotIsInstance(caught.exception, models.OutputLimit)
        for target, replies in [(4096,[models.OutputLimit("length"),first,second]),(16384,[first,second])]:
            req = dict(self.request("codex", tokens=None), output_target=target)
            with patch.object(models, "_codex", side_effect=replies) as generate:
                result = models.execute(req)
            self.assertEqual(result["generation"], {"calls":len(replies),"sections":2,"max_output_tokens":None})
            self.assertEqual([c["text"] for c in result["data"]["claims"]],["One paper.","Conclusion."])
            calls = generate.call_args_list
            self.assertIn("1/2", calls[-2].args[2])
            self.assertIn("2/2", calls[-1].args[2])
            self.assertTrue(all(c.args[0]["settings"]["max_output_tokens"] is None for c in calls))
        with patch.object(models, "_codex", side_effect=models.OutputLimit("length")) as generate:
            with self.assertRaises(models.OutputLimit):
                models.execute(self.request("codex", tokens=None))
            self.assertEqual(generate.call_count,2)
        second["claims"][0]["quote"] = "unverified"
        with patch.object(models, "_codex", side_effect=[first,second]):
            with self.assertRaises(models.ModelError):
                models.execute(req)


if __name__ == "__main__":
    unittest.main()
