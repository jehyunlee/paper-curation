import os
import json
import sys
import unittest
import weakref
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from lib.text_providers import (ProviderSelectionError, ProviderTruncatedError,
                                ProviderResponseError, UnsupportedCapabilityError,
                                generate_structured)


class TextProviderTests(unittest.TestCase):
    def _generate(self, provider):
        return generate_structured(provider, None, "system", "prompt", {"type": "object"},
                                   capability="summary", max_output_tokens=7)

    def test_subscription_answers_text_tasks_without_api_credentials(self):
        from lib import text_providers
        schema = {"type": "object", "properties": {"ok": {"type": "boolean"}},
                  "required": ["ok"], "additionalProperties": False}
        ref = text_providers.SUBSCRIPTION_REF
        with patch("lib.claude_subscription.generate", return_value={"ok": True}) as cli, \
                patch("lib.text_providers._credential") as key:
            for capability in ("summary", "chat", "comparison"):
                result = generate_structured("anthropic", None, "system", "prompt", schema,
                                             capability=capability, max_output_tokens=7,
                                             credential_ref=ref)
                self.assertEqual(result["model"], text_providers.SUBSCRIPTION_MODEL)
            with self.assertRaises(ProviderSelectionError):
                generate_structured("openai", None, "system", "prompt", schema, capability="summary",
                                    max_output_tokens=7, credential_ref=ref)
        key.assert_not_called()
        self.assertEqual(cli.call_count, 3)
        from lib import claude_subscription
        self.assertEqual(claude_subscription.MODEL, text_providers.SUBSCRIPTION_MODEL)

    def test_cloud_clients_disable_implicit_retries_and_bound_output(self):
        anthropic_client = unittest.mock.Mock()
        anthropic_client.return_value.messages.create.return_value = SimpleNamespace(
            stop_reason="tool_use",
            content=[SimpleNamespace(type="tool_use", name="emit_json", input={"ok": True})],
            usage=SimpleNamespace(input_tokens=1, output_tokens=2))
        openai_client = unittest.mock.Mock()
        openai_client.return_value.chat.completions.create.return_value = SimpleNamespace(
            choices=[SimpleNamespace(finish_reason="stop", message=SimpleNamespace(content='{"ok": true}'))],
            usage=SimpleNamespace(prompt_tokens=1, completion_tokens=2))
        google_client = unittest.mock.Mock()
        google_client.return_value.models.generate_content.return_value = SimpleNamespace(
            text='{"ok": true}', candidates=[], usage_metadata=SimpleNamespace(
                prompt_token_count=1, candidates_token_count=2))
        anthropic = SimpleNamespace(Anthropic=anthropic_client, transform_schema=lambda schema: schema)
        openai = SimpleNamespace(OpenAI=openai_client)
        retry_options = unittest.mock.Mock()
        http_options = unittest.mock.Mock()
        generate_config = unittest.mock.Mock()
        google_genai = SimpleNamespace(Client=google_client, types=SimpleNamespace(
            HttpOptions=http_options, HttpRetryOptions=retry_options,
            GenerateContentConfig=generate_config))
        with patch("lib.text_providers._credential", return_value="secret"), patch.dict(
                sys.modules, {"anthropic": anthropic, "openai": openai,
                              "google": SimpleNamespace(genai=google_genai),
                              "google.genai": google_genai,
                              "google.genai.types": google_genai.types}):
            self._generate("anthropic")
            self._generate("openai")
            self._generate("google")
        self.assertEqual(anthropic_client.call_args.kwargs["max_retries"], 0)
        self.assertEqual(openai_client.call_args.kwargs["max_retries"], 0)
        self.assertEqual(anthropic_client.return_value.messages.create.call_args.kwargs["max_tokens"], 7)
        # Forced tool use is strict, so the grammar keeps every required field.
        tool, = anthropic_client.return_value.messages.create.call_args.kwargs["tools"]
        self.assertIs(tool["strict"], True)
        self.assertEqual(openai_client.return_value.chat.completions.create.call_args.kwargs["max_completion_tokens"], 7)
        # Gemini bills thinking inside max_output_tokens; the visible cap rides on top.
        from lib.text_providers import REASONING_ALLOWANCE, output_token_bound
        self.assertEqual(generate_config.call_args.kwargs["max_output_tokens"], 7 + REASONING_ALLOWANCE)
        self.assertEqual(output_token_bound("anthropic", "claude-sonnet-5", 7), 7)
        self.assertEqual(output_token_bound("google", "gemini-4-neon", 7), 7 + REASONING_ALLOWANCE)
        self.assertEqual(retry_options.call_args.kwargs["attempts"], 1)

    def _anthropic_json(self, text, stop_reason="end_turn"):
        """Run a Sonnet 5.5 data-artifacts call against a fake streaming client."""
        client = unittest.mock.MagicMock()
        stream = client.return_value.messages.stream.return_value.__enter__.return_value
        stream.get_final_message.return_value = SimpleNamespace(
            stop_reason=stop_reason,
            content=[SimpleNamespace(type="thinking", thinking=""), SimpleNamespace(type="text", text=text)],
            usage=SimpleNamespace(input_tokens=1, output_tokens=2))
        anthropic = SimpleNamespace(Anthropic=client, transform_schema=lambda schema: schema)
        with patch("lib.text_providers._credential", return_value="secret"), \
             patch.dict(sys.modules, {"anthropic": anthropic}):
            result = generate_structured("anthropic", "claude-sonnet-5-5", "s", "p", {"type": "object"},
                                         capability="data_artifacts", max_output_tokens=2500)
        return result, client

    def test_adaptive_thinking_models_get_the_reasoning_allowance_on_top(self):
        # Sonnet 5.5 thinks before a structured answer; 1,291 thinking tokens
        # truncated a 2,500-token Data Artifacts call (review 14066).
        from lib.text_providers import REASONING_ALLOWANCE, output_token_bound
        result, client = self._anthropic_json('{"ok": true}')
        self.assertEqual(result["data"], {"ok": True})
        kwargs = client.return_value.messages.stream.call_args.kwargs
        self.assertEqual(kwargs["max_tokens"], 2500 + REASONING_ALLOWANCE)
        self.assertEqual(output_token_bound("anthropic", "claude-sonnet-5-5", 2500), 2500 + REASONING_ALLOWANCE)
        client.return_value.messages.create.assert_not_called()

    def test_adaptive_thinking_truncation_still_fails(self):
        with self.assertRaises(ProviderTruncatedError):
            self._anthropic_json('{"ok": tr', stop_reason="max_tokens")

    def _local_response(self, open_chat, body):
        response = open_chat.return_value.__enter__.return_value
        response.read.return_value = json.dumps(body).encode()

    def test_local_only_permits_loopback(self):
        with patch.dict(os.environ, {"OMLX_URL": "http://example.test:8001"}):
            with self.assertRaises(ProviderSelectionError):
                generate_structured("local", None, "s", "p", {"type": "object"},
                                    capability="summary", max_output_tokens=4)

    def test_local_requests_strict_json_schema_from_omlx(self):
        with patch("lib.local_llm.open_chat") as open_chat:
            self._local_response(open_chat, {"choices": [{"finish_reason": "stop", "message": {"content": '{"ok": true}'}}],
                                             "usage": {"prompt_tokens": 3, "completion_tokens": 2}})
            result = self._generate("local")
        args, kwargs = open_chat.call_args
        self.assertEqual(args[1:3], ("prompt", 7))
        # The grammar alone left the earlier local model (Qwen4) guessing field meanings; the prompt states the schema too.
        self.assertTrue(args[0].startswith("system\nReturn ONLY a JSON object"))
        self.assertIn(json.dumps(kwargs["json_schema"]), args[0])
        self.assertIs(kwargs["stream"], False)
        self.assertEqual(kwargs["json_schema"], {"type": "object", "additionalProperties": False})
        self.assertEqual(result["data"], {"ok": True})
        self.assertEqual(result["usage"], {"input_tokens": 3, "output_tokens": 2})

    def test_google_client_remains_alive_through_request(self):
        class Models:
            def __init__(self, owner):
                self.owner = weakref.ref(owner)

            def generate_content(self, **kwargs):
                if self.owner() is None:
                    raise RuntimeError("client was closed before request")
                return SimpleNamespace(
                    text='{"ok": true}', candidates=[], usage_metadata=None)

        class Client:
            def __init__(self, **kwargs):
                self.models = Models(self)

        with patch("lib.text_providers._credential", return_value="test"), patch("google.genai.Client", Client):
            self.assertEqual(self._generate("google")["data"], {"ok": True})

    def test_local_server_down_does_not_fallback(self):
        with patch.dict(os.environ, {"OMLX_URL": "http://127.0.0.1:1", "OMLX_API_KEY": "test"}):
            with self.assertRaises(Exception) as raised:
                generate_structured("local", None, "s", "p", {"type": "object"},
                                    capability="summary", max_output_tokens=4)
        self.assertNotIn("test", str(raised.exception).lower())

    def test_review_rejects_local_before_network(self):
        with patch("lib.local_llm.open_chat") as open_chat, self.assertRaises(UnsupportedCapabilityError):
            generate_structured("local", None, "s", "p", {"type": "object"},
                                capability="review", max_output_tokens=4)
        open_chat.assert_not_called()

    def test_truncated_local_response_fails(self):
        with patch("lib.local_llm.open_chat") as open_chat:
            self._local_response(open_chat, {"choices": [{"finish_reason": "length", "message": {"content": "{"}}]})
            with self.assertRaises(ProviderTruncatedError):
                generate_structured("local", None, "s", "p", {"type": "object"},
                                    capability="summary", max_output_tokens=4)

    def test_schema_rejects_wrong_field_type(self):
        with patch("lib.local_llm.open_chat") as open_chat:
            self._local_response(open_chat, {"choices": [{"finish_reason": "stop", "message": {"content": '{"score": "five"}'}}]})
            with self.assertRaises(ProviderResponseError):
                generate_structured("local", None, "s", "p",
                                    {"type": "object", "properties": {"score": {"type": "integer"}}, "required": ["score"]},
                                    capability="summary", max_output_tokens=4)

if __name__ == "__main__": unittest.main()
