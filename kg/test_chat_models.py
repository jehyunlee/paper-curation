"""Provider-parameter and Codex isolation checks; all inference is replaced."""
from __future__ import annotations

import json
import os
import tempfile
import threading
import types as simpletypes
import unittest
import warnings
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.error import HTTPError

from kg import chat_models as models


class AdapterTests(unittest.TestCase):
    def setUp(self):
        models._pipeline()
        self.enterContext(patch("lib.credentials.resolve_credential",
                                side_effect=AssertionError("Unexpected credential lookup")))
        logs = tempfile.TemporaryDirectory()
        self.addCleanup(logs.cleanup)
        self.generation_error_log = Path(logs.name) / "logs/kg-generation-errors.jsonl"
        self.enterContext(patch.object(models, "GENERATION_ERROR_LOG", self.generation_error_log))

    def exhaust_subscription(self):
        # These tests exercise the SDK adapters after the subscription has run out.
        return self.enterContext(patch.object(models.subscription_cli, "generate",
                                              side_effect=models.subscription_cli.QuotaExhausted("quota")))

    def generation_events(self):
        if not self.generation_error_log.exists():
            return []
        return [json.loads(line) for line in self.generation_error_log.read_text().splitlines()]

    def request(self, provider, effort="low", tokens=4096):
        return {"provider": provider, "model": models.MODELS.get(provider, "test-codex"),
                "params": {"sources": [{"id": "G1", "title": "Facts", "text": "One paper."}], "question": "How many?"},
                "settings": {"effort": effort, "max_output_tokens": tokens}}

    def reply(self):
        return {"status": "completed", "claims": [{"text": "One paper.", "source_id": "G1", "quote": "One paper."}]}

    def test_local_memory_retry_only_after_eviction(self):
        from io import BytesIO
        request = self.request("local", effort="none")
        def failure(code):
            return HTTPError("http://localhost", code, "PRIVATE", {}, None)
        reply = {"choices": [{"message": {"content": json.dumps(self.reply())}}]}
        with patch("lib.local_embed.unload_for_generation", return_value=True) as unload, \
             patch("lib.local_llm.open_chat", side_effect=[failure(507), BytesIO(json.dumps(reply).encode())]) as call:
            self.assertEqual(models._local(request, "s", "u", {}), self.reply())
            unload.assert_called_once_with()
            self.assertEqual(call.call_args_list[0], call.call_args_list[1])
        for code, freed, calls in [(401, True, 1), (507, False, 1), (507, True, 2)]:
            with patch("lib.local_embed.unload_for_generation", return_value=freed) as unload, \
                 patch("lib.local_llm.open_chat", side_effect=failure(code)) as call, \
                 self.assertRaises(HTTPError) as raised:
                models._local(request, "s", "u", {})
            self.assertEqual(call.call_count, calls)
            self.assertEqual(unload.call_count, int(code == 507))
            message = models._diagnostic_error_message(raised.exception, "generation", "id", logged=True)
            self.assertNotIn("PRIVATE", message)
            self.assertEqual("local_memory_limit" in message, code == 507)

    def test_execute_logs_allowlisted_sdk_status_and_safe_landscape_batch(self):
        self.exhaust_subscription()
        from google.genai.errors import APIError

        request = self.request("google")
        request.update(landscape=True, file="PRIVATE_FILE")
        request["params"]["question"] = "PRIVATE_QUESTION"
        request["params"]["sources"] = [
            {"id": "G1", "title": "PRIVATE_TITLE", "text": "PRIVATE_SOURCE"},
            {"id": "G2", "title": "Paper", "text": "Evidence."},
            {"id": "private-id", "title": "Private", "text": "Must not be logged."},
            {"id": "G3", "title": "Another paper", "text": "Evidence."},
        ]
        api_error = APIError(429, {"message": "PRIVATE_RESPONSE PRIVATE_KEY"})
        with patch.object(models.landscape_report, "sections", return_value=[request]), \
                patch.object(models, "prompt_for", return_value=("PRIVATE_PROMPT", "PRIVATE_PROMPT", {})), \
                patch.object(models, "_google", side_effect=[models.OutputLimit("limit"), api_error]):
            with self.assertRaises(models.ModelError) as caught:
                models.execute(request)

        [event] = self.generation_events()
        self.assertEqual(event["provider"], "google")
        self.assertEqual(event["phase"], "generation")
        self.assertEqual(event["category"], "provider")
        self.assertEqual(event["code"], "rate_limit")
        self.assertEqual(event["exception_class"], "APIError")
        self.assertEqual(event["status_code"], 429)
        self.assertEqual(event["attempt"], 2)
        self.assertEqual(event["batch_ids"], ["G2", "G3"])
        self.assertRegex(event["run_id"], r"^[0-9a-f]{32}$")
        self.assertIn(event["run_id"], str(caught.exception))
        self.assertIn("generation: rate_limit", str(caught.exception))
        self.assertIn("모델 제공자의 호출 한도에 도달했습니다.", str(caught.exception))
        serialized = json.dumps(event)
        for secret in ("PRIVATE_QUESTION", "PRIVATE_TITLE", "PRIVATE_SOURCE", "PRIVATE_RESPONSE",
                       "PRIVATE_KEY", "PRIVATE_PROMPT", "PRIVATE_FILE", "private-id"):
            self.assertNotIn(secret, serialized)
        self.assertEqual(self.generation_error_log.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.generation_error_log.parent.stat().st_mode & 0o777, 0o700)

    def test_provider_bad_request_is_not_mislabeled_as_schema_validation(self):
        self.exhaust_subscription()
        from google.genai.errors import APIError

        with patch.object(models, "_google", side_effect=APIError(400, {"message": "PRIVATE_REQUEST"})), \
                self.assertRaises(models.ModelError) as caught:
            models.execute(self.request("google"))
        [event] = self.generation_events()
        self.assertEqual(event["phase"], "generation")
        self.assertEqual(event["category"], "provider")
        self.assertEqual(event["code"], "provider_bad_request")
        self.assertEqual(event["status_code"], 400)
        self.assertIn(event["run_id"], str(caught.exception))
        self.assertIn("generation: provider_bad_request", str(caught.exception))
        self.assertNotIn("schema", json.dumps(event))
        self.assertNotIn("PRIVATE_REQUEST", json.dumps(event))

    def test_anthropic_status_subclasses_keep_safe_mro_statuses(self):
        self.exhaust_subscription()
        import anthropic
        import httpx

        for error_type, status, code in (
                (anthropic.AuthenticationError, 401, "authentication_error"),
                (anthropic.PermissionDeniedError, 403, "permission_denied")):
            with self.subTest(exception=error_type.__name__):
                response = httpx.Response(status, request=httpx.Request("POST", "https://api.anthropic.com"))
                error = error_type("PRIVATE_RESPONSE PRIVATE_KEY", response=response, body={"message": "private"})
                with patch.object(models, "_anthropic", side_effect=error), self.assertRaises(models.ModelError) as caught:
                    models.execute(self.request("anthropic"))
                [event] = self.generation_events()
                self.assertEqual(event["exception_class"], error_type.__name__)
                self.assertEqual(event["status_code"], status)
                self.assertEqual(event["code"], code)
                self.assertIn(event["run_id"], str(caught.exception))
                self.assertNotIn("PRIVATE_", json.dumps(event) + str(caught.exception))
                self.generation_error_log.unlink()

    def test_execute_retries_only_failed_landscape_validation_batch(self):
        self.exhaust_subscription()
        import lib.text_providers

        detail_error = models.landscape_report.DetailValidationError
        validation_failures = (
            (lambda: lib.text_providers.ProviderSchemaError("PRIVATE_SCHEMA"), "schema_validation", "schema_invalid",
             None),
            (lambda: detail_error("PRIVATE_EVIDENCE"), "evidence_validation", "evidence_invalid", None),
            (lambda: detail_error("PRIVATE_EVIDENCE", "PRIVATE_REASON"), "evidence_validation", "evidence_invalid",
             None),
            (lambda: detail_error("PRIVATE_EVIDENCE", "batch_incomplete"), "evidence_validation", "evidence_invalid",
             "batch_incomplete"),
        )
        for make_error, phase, code, reason in validation_failures:
            with self.subTest(phase=phase, reason=reason):
                request = self.request("google")
                request["landscape"] = True
                scope = {"id": "G1", "text": "scope"}
                papers = [{"id": sid, "text": "Evidence."} for sid in ("G2", "G3")]
                parts = [{**request, "params": {"question": "PRIVATE_QUESTION", "sources": [scope, paper]}}
                         for paper in papers]
                calls, systems = {}, {}

                def generate(part, system, user, schema):
                    sid = part["params"]["sources"][1]["id"]
                    calls[sid] = calls.get(sid, 0) + 1
                    systems.setdefault(sid, []).append(system)
                    if sid == "G3" and calls[sid] == 1:
                        raise models.OutputLimit("length")
                    return {"source_id": sid, "attempt": calls[sid]}

                def validate(data, schema, part):
                    if data["source_id"] == "G2" and data["attempt"] == 1:
                        raise make_error()
                    sid = data["source_id"]
                    return [{"source_id": sid, "text": "Finding.", "quote": "Evidence."}]

                with patch.object(models.landscape_report, "sections", return_value=parts), \
                        patch.object(models, "prompt_for", return_value=("BASE_SYSTEM", "PRIVATE_USER", {})), \
                        patch.object(models, "_google", side_effect=generate), \
                        patch.object(models, "_validated", side_effect=validate):
                    result = models.execute(request)

                self.assertEqual(calls, {"G2": 2, "G3": 2})
                self.assertEqual(result["generation"]["calls"], 4)
                self.assertEqual([claim["source_id"] for claim in result["data"]["claims"]], ["G2", "G3"])
                self.assertNotEqual(systems["G2"][0], systems["G2"][1])
                self.assertIn("검증 재시도 지침", systems["G2"][1])
                self.assertIn("수정 대상 논문 ID: G2", systems["G2"][1])
                self.assertEqual(systems["G3"], ["BASE_SYSTEM", "BASE_SYSTEM"])
                [event] = self.generation_events()
                self.assertEqual((event["phase"], event["code"]), (phase, code))
                self.assertEqual(event.get("reason"), reason)
                self.assertEqual(event["batch_ids"], ["G2"])
                self.assertEqual(event["attempt"], 1)
                self.assertNotIn("PRIVATE_", json.dumps(event))
                self.generation_error_log.unlink()

    def test_local_selected_sentence_retries_only_once_without_reusing_unsafe_text(self):
        request = self.request("local", effort="none")
        request["inquiry"] = dict(kind="method", groups={"방법": ["G2"]}, select_sentences=True)
        request["params"]["sources"].append(dict(id="G2", title="Study", text="자료\n결과 · 시험 정확도는 72%였다."))
        bad = dict(status="completed", claims=[dict(axis="성능", id0="A1", conclusion="정확도는 99%였다.")])
        good = dict(status="completed", claims=[dict(axis="검증", id0="A1", conclusion="별도의 검증이 필요함")])
        with patch.object(models, "_local", side_effect=[bad, good]) as local:
            result = models.execute(request)
        self.assertEqual(result["status"], "completed")
        self.assertNotIn("99%", str(result))
        self.assertIn("72%", str(result))
        self.assertEqual(local.call_count, 2)
        self.assertIn("검증 재시도", local.call_args.args[1])
        self.assertNotIn("99%", str(local.call_args))
        with patch.object(models, "_local", return_value=bad) as local:
            with self.assertRaises(models.ModelError):
                models.execute(request)
        self.assertEqual(local.call_count, 2)

    def test_failed_landscape_validation_retry_is_bounded_and_deduplicated(self):
        self.exhaust_subscription()
        request = self.request("google")
        request["landscape"] = True
        scope = {"id": "G1", "text": "scope"}
        paper = {"id": "G2", "text": "Evidence."}
        part = {**request, "params": {"question": "PRIVATE_QUESTION", "sources": [scope, paper]}}
        systems = []

        def generate(call, system, user, schema):
            systems.append(system)
            return {}

        def validate(data, schema, part):
            raise models.landscape_report.DetailValidationError("PRIVATE_VALIDATION_MESSAGE")

        with patch.object(models.landscape_report, "sections", return_value=[part]), \
                patch.object(models, "prompt_for", return_value=("BASE_SYSTEM", "PRIVATE_USER", {})), \
                patch.object(models, "_google", side_effect=generate) as model_call, \
                patch.object(models, "_validated", side_effect=validate), \
                self.assertRaises(models.ModelError) as caught:
            models.execute(request)

        self.assertEqual(model_call.call_count, 2)
        self.assertEqual(len(systems), 2)
        self.assertIn("수정 대상 논문 ID: G2", systems[1])
        events = self.generation_events()
        self.assertEqual(len(events), 2)
        self.assertEqual([event["attempt"] for event in events], [1, 2])
        self.assertEqual({(event["run_id"], event["code"], tuple(event["batch_ids"])) for event in events},
                         {(events[0]["run_id"], "evidence_invalid", ("G2",))})
        self.assertIn(events[0]["run_id"], str(caught.exception))
        self.assertIn("evidence_validation: evidence_invalid", str(caught.exception))
        self.assertIn("답변의 인용 근거를 검증하지 못했습니다.", str(caught.exception))
        self.assertNotIn("PRIVATE_", json.dumps(events) + str(caught.exception))

    def test_landscape_programming_validation_error_is_not_retried(self):
        self.exhaust_subscription()
        request = self.request("google")
        request["landscape"] = True
        scope, paper = {"id": "G1", "text": "scope"}, {"id": "G2", "text": "Evidence."}
        part = {**request, "params": {"question": "PRIVATE_QUESTION", "sources": [scope, paper]}}
        with patch.object(models.landscape_report, "sections", return_value=[part]), \
                patch.object(models, "prompt_for", return_value=("system", "user", {})), \
                patch.object(models, "_google", return_value={}) as model_call, \
                patch.object(models, "_validated", side_effect=RuntimeError("PRIVATE_BUG")), \
                self.assertRaises(models.ModelError) as caught:
            models.execute(request)
        model_call.assert_called_once()
        [event] = self.generation_events()
        self.assertEqual((event["phase"], event["code"]), ("internal", "internal_error"))
        self.assertIn(event["run_id"], str(caught.exception))
        self.assertNotIn("PRIVATE_", json.dumps(event) + str(caught.exception))

    def test_local_landscape_validation_retry_stays_with_local_provider(self):
        request = self.request("local")
        request["landscape"] = True
        scope = {"id": "G1", "text": "scope"}
        papers = [{"id": sid, "text": "Evidence."} for sid in ("G2", "G3")]
        parts = [{**request, "params": {"question": "PRIVATE_QUESTION", "sources": [scope, paper]}}
                 for paper in papers]
        calls, retry_timeout = {}, []

        def generate(part, system, user, schema):
            sid = part["params"]["sources"][1]["id"]
            calls[sid] = calls.get(sid, 0) + 1
            if sid == "G2" and calls[sid] == 2:
                retry_timeout.append(part["timeout"])
            return {"source_id": sid, "attempt": calls[sid]}

        def validate(data, schema, part):
            if data["source_id"] == "G2" and data["attempt"] == 1:
                raise models.landscape_report.DetailValidationError("PRIVATE_EVIDENCE")
            sid = data["source_id"]
            return [{"source_id": sid, "text": "근거를 확인함.", "quote": "Evidence."}]

        with patch.object(models.landscape_report, "sections", return_value=parts), \
                patch.object(models, "prompt_for", return_value=("BASE_SYSTEM", "PRIVATE_USER", {})), \
                patch.object(models, "_local", side_effect=generate), \
                patch.object(models, "_validated", side_effect=validate):
            result = models.execute(request)

        self.assertEqual(calls, {"G2": 2, "G3": 1})
        self.assertEqual(len(retry_timeout), 1)
        self.assertGreaterEqual(retry_timeout[0], 1)
        self.assertLessEqual(retry_timeout[0], 570)
        self.assertEqual([claim["source_id"] for claim in result["data"]["claims"]], ["G2", "G3"])
        [event] = self.generation_events()
        self.assertEqual(event["provider"], "local")
        self.assertEqual(event["batch_ids"], ["G2"])
        self.assertNotIn("PRIVATE_", json.dumps(event))

    def test_execute_separates_schema_and_evidence_validation_diagnostics(self):
        self.exhaust_subscription()
        invalid_schema = {"status": "completed", "claims": [], "PRIVATE_MODEL_CONTENT": "hidden"}
        invalid_evidence = {"status": "completed", "claims": [{
            "text": "PRIVATE_MODEL_CONTENT", "source_id": "G1", "quote": "PRIVATE_QUOTE"}]}
        for reply, phase, code, exception_class in (
                (invalid_schema, "schema_validation", "schema_invalid", "ProviderSchemaError"),
                (invalid_evidence, "evidence_validation", "evidence_invalid", "TextProviderError")):
            with self.subTest(phase=phase):
                request = self.request("google")
                request["params"]["question"] = "PRIVATE_QUESTION"
                request["params"]["sources"][0]["text"] = "PRIVATE_SOURCE"
                with patch.object(models, "_google", return_value=reply) as generate, self.assertRaises(models.ModelError):
                    models.execute(request)
                generate.assert_called_once()
                [event] = self.generation_events()
                self.assertEqual(event["phase"], phase)
                self.assertEqual(event["category"], "validation")
                self.assertEqual(event["code"], code)
                self.assertEqual(event["exception_class"], exception_class)
                serialized = json.dumps(event)
                for secret in ("PRIVATE_MODEL_CONTENT", "PRIVATE_QUOTE", "PRIVATE_QUESTION", "PRIVATE_SOURCE"):
                    self.assertNotIn(secret, serialized)
                self.generation_error_log.unlink()

    def general(self, provider, *claims):
        request = self.request(provider)
        request["params"]["sources"] = [{"id": "G1", "title": "Facts",
                                         "text": "- **Gap**: First fact.\nSecond fact. Third fact. Fourth fact."}]
        return request, {"status": "completed", "claims": [
            {"text": text, "source_id": source_id, "quote": quote} for text, source_id, quote in claims]}

    def test_measurement_instruction_covers_every_general_provider(self):
        local = self.request("local")
        system, user, schema = models.prompt_for(local)
        for phrase in ("한 가지 사실이나 한계", "text와 quote에 그대로", "수치, 단위, 지표, 비교 대상, 조건",
                       "질문이나 다른 출처", "claim을 나누세요"):
            self.assertIn(phrase, system)
        for provider in ("google", "anthropic", "codex"):
            other, prompt, spec = models.prompt_for(self.request(provider))
            self.assertIn("수치", other)
            self.assertTrue(system.endswith(other))
            self.assertEqual((prompt, spec), (user, schema))
        for key, module in (("answer_plan", models.answer_plan), ("landscape", models.landscape_report),
                            ("inquiry", models.inquiry)):
            with patch.object(module, "prompt", return_value=("special", "body", {})):
                self.assertEqual(models.prompt_for(dict(local, **{key: True})), ("special", "body", {}))
        with patch.object(models.comparison, "prompt", return_value=({}, "body", None)), \
                patch.object(models.research, "passages", return_value=(["passage"], "body")), \
                patch.object(models.research, "report_schema", return_value={}):
            for key in ("paper_comparison", "institution_survey"):
                self.assertEqual(models.prompt_for(dict(local, **{key: True})),
                                 models.prompt_for(dict(local, provider="google", **{key: True})))

    def test_local_general_rejects_number_borrowed_from_question_and_other_paper(self):
        request, reply = self.general("local", ("오류율은 90%임.", "G1", "오류율은 10%임."))
        request["params"].update(question="오류율은 90%였어?", sources=[
            dict(id="G1", title="첫 논문", text="오류율은 10%임."),
            dict(id="G2", title="둘째 논문", text="오류율은 90%임.")])
        with patch.object(models, "_local", return_value=reply) as adapter, self.assertRaises(models.ModelError):
            models.execute(request)
        self.assertEqual(adapter.call_count, 2)
        events = self.generation_events()
        self.assertEqual([event["attempt"] for event in events], [1, 2])
        self.assertEqual({(e["run_id"], e["route"], e["reason"]) for e in events},
                         {(events[0]["run_id"], "general", "measurement_mismatch")})

    def test_measurement_diagnostic_counts_all_failures_beyond_the_logged_sample(self):
        issues = ["unit"] + ["metric"] * 4 + ["condition"] * 3 + ["value"] * 7 + ["direction", "PRIVATE_ISSUE"]
        error = models._measurement_error([(i, "text", issue) for i, issue in enumerate(issues, 1)])
        logged = models._log_execution_failure(error, "evidence_validation", self.request("google"), "run")
        message = models._diagnostic_error_message(error, "evidence_validation", "run", logged=logged)
        self.assertIn("17건", message)
        self.assertIn("수치 7건, 지표 4건, 측정 조건 3건, 기타 3건", message)
        self.assertIn("오류 기록 run", message)
        [event] = self.generation_events()
        self.assertEqual((event["mismatch_count"], len(event["mismatches"])), (17, 8))
        self.assertNotIn("PRIVATE_ISSUE", str((event, message)))

    def test_measurement_diagnostic_uses_safe_fallback_for_unknown_or_missing_detail(self):
        for issues in ([(1, "text", "PRIVATE_ISSUE")], []):
            error = models._measurement_error(issues)
            message = models._diagnostic_error_message(error, "evidence_validation", "run", logged=False)
            self.assertIn("측정 근거", message)
            self.assertIn("요청 참조 run", message)
            self.assertNotIn("PRIVATE_ISSUE", message)
            self.assertNotIn("0건", message)

    def test_measurement_retry_keeps_model_sources_and_schema_without_replaying_model_text(self):
        quote = "테스트 세트에서 정확도는 72%였다."
        for provider in ("anthropic", "google", "codex", "local"):
            with self.subTest(provider=provider), patch.object(models.subscription_cli, "generate") as cli, \
                    patch.object(models, "_codex") as codex, patch.object(models, "_local") as local, \
                    patch.object(models, "_anthropic") as claude_api, patch.object(models, "_google") as gemini_api:
                request, bad = self.general(provider, ("PRIVATE_REPLY 정확도는 99%였다.", "G1", quote))
                request["params"]["sources"][0]["text"] = quote
                _, good = self.general(provider, (quote, "G1", quote))
                selected = {"codex": codex, "local": local}.get(provider, cli)
                selected.side_effect = [bad, good]
                result = models.execute(request)
                self.assertEqual([c["text"] for c in result["data"]["claims"]], [quote])
                first, retry = [call.args[-4:] for call in selected.call_args_list]
                if selected is cli:
                    self.assertEqual([call.args[0] for call in cli.call_args_list], [provider, provider])
                for args in (first, retry):
                    self.assertEqual((args[0]["provider"], args[0]["model"]), (provider, request["model"]))
                self.assertEqual(first[2:], retry[2:])
                self.assertIn("검증 재시도", retry[1])
                self.assertTrue(0 < retry[0]["timeout"] <= 570)
                for other in (cli, codex, local, claude_api, gemini_api):
                    if other is not selected:
                        other.assert_not_called()
                if provider != "local":
                    self.assertEqual(result["generation"]["calls"], 2)
                    self.assertNotIn("api_fallback", result["generation"])
                [event] = self.generation_events()
                self.assertEqual((event["provider"], event["route"], event["attempt"], event["reason"]),
                                 (provider, "general", 1, "measurement_mismatch"))
                self.assertEqual(event["mismatches"], [dict(row=1, field="text", issue="value")])
                self.assertNotIn("PRIVATE_REPLY", str((retry, result, event)))
                self.generation_error_log.unlink()

    def test_subscription_measurement_retry_stops_after_two_invalid_attempts(self):
        request, bad = self.general("anthropic", ("PRIVATE_REPLY 오차 72%.", "G1", "정확도 72%."))
        request["params"]["sources"][0]["text"] = "정확도 72%."
        with patch.object(models.subscription_cli, "generate", return_value=bad) as cli, \
                patch.object(models, "_anthropic") as paid, self.assertRaises(models.ModelError) as caught:
            models.execute(request)
        self.assertEqual(cli.call_count, 2)
        paid.assert_not_called()
        events = self.generation_events()
        self.assertEqual([e["attempt"] for e in events], [1, 2])
        self.assertEqual({e["run_id"] for e in events}, {events[0]["run_id"]})
        for event in events:
            self.assertEqual(event["mismatches"], [dict(row=1, field="text", issue="metric")])
        self.assertIn("지표", str(caught.exception))
        self.assertIn(events[0]["run_id"], str(caught.exception))
        self.assertNotIn("PRIVATE_REPLY", str((events, cli.call_args, str(caught.exception))))

    def test_remote_inquiry_retry_is_grounded_in_selected_sentence_not_paper_header(self):
        request = self.request("anthropic")
        request["inquiry"] = dict(kind="method", groups={"평가": ["G2"]}, select_sentences=True)
        sentence = "시험 데이터에서 정확도는 72%였다."
        request["params"]["sources"].append(dict(id="G2", title="실험", text="정확도는 99%였다.\n" + sentence))
        row = dict(axis="검증", id0="A1", conclusion="독립적인 평가가 필요함")
        bad = dict(status="completed", claims=[dict(row, conclusion="정확도는 99%였다.")])
        good = dict(status="completed", claims=[row])
        with patch.object(models.subscription_cli, "generate", side_effect=[bad, good]) as cli:
            result = models.execute(request)
        self.assertEqual(cli.call_count, 2)
        [claim] = result["data"]["claims"]
        self.assertEqual(claim["columns"], ["검증", sentence, row["conclusion"]])
        self.assertNotIn("99%", claim["text"])
        [event] = self.generation_events()
        self.assertEqual((event["route"], event["mismatches"][0]["field"]), ("inquiry", "conclusion"))

    def test_paper_comparison_retries_a_measurement_borrowed_from_the_other_column(self):
        request = self.request("google")
        request["paper_comparison"] = True
        left, right = "정확도는 72%였다.", "정확도는 89%였다."
        request["params"]["sources"].extend([dict(id="G2", title="왼쪽", text=left),
                                             dict(id="G3", title="오른쪽", text=right)])
        row = dict(heading="평가", left="G2.1", right="G3.1", first=left, second=right,
                   synthesis="두 연구의 평가 조건을 확인해야 한다.")
        bad = dict(status="completed", claims=[dict(row, first=right)])
        good = dict(status="completed", claims=[row])
        with patch.object(models.subscription_cli, "generate", side_effect=[bad, good]) as cli:
            result = models.execute(request)
        self.assertEqual(cli.call_count, 2)
        [claim] = result["data"]["claims"]
        self.assertEqual(claim["columns"], ["평가", left, right])
        self.assertEqual((claim["quote"], claim["other_quote"]), (left, right))
        [event] = self.generation_events()
        self.assertEqual((event["route"], event["mismatches"][0]["field"]), ("paper_comparison", "first"))

    def test_after_subscription_quota_both_paid_measurement_attempts_count(self):
        cli = self.exhaust_subscription()
        quote = "정확도는 72% 미만이었다."
        request, bad = self.general("google", ("정확도는 72% 이상이었다.", "G1", quote))
        request["params"]["sources"][0]["text"] = quote
        _, good = self.general("google", (quote, "G1", quote))
        replies = iter((bad, good))

        def paid(req, system, user, schema):
            models._record_usage(req, 100, 200)
            return next(replies)

        with patch.object(models, "_google", side_effect=paid) as api:
            info = models.execute(request)["generation"]
        cli.assert_called_once()
        self.assertEqual((api.call_count, info["calls"]), (2, 2))
        self.assertEqual((info["api_fallback"], info["cost_basis"]), ("subscription_limit", "usage"))
        self.assertEqual(info["estimated_cost_usd"], 0.0066)

    def selection_request(self, effort="none"):
        request = self.request("local", effort)
        lines = ["오류율은 10%임.", "외부 데이터는 평가하지 않았다.", "두 가지 방법을 비교했다.", "추가 실험이 필요하다."]
        request["params"].update(question="PRIVATE_CONTEXT", sources=[
            dict(id="G1", title="Facts", text="PRIVATE_FACTS"),
            dict(id="G2", title="첫 논문", text="PRIVATE_NOTES\n- " + "\n".join(lines)),
            dict(id="G3", title="둘째 논문", text="오류율은 90%임.")])
        request["review_selection"] = {
            "question": "첫 논문의 오류율은?",
            "passages": {f"G2:L{i}": dict(source_id="G2", quote=line, title="첫 논문", note="PRIVATE_NOTE")
                         for i, line in enumerate(lines, 1)}}
        return request

    def test_review_selection_sends_only_candidates_and_uses_grammar_without_thinking(self):
        for effort in ("none", "low"):
            request = self.selection_request(effort)
            system, user, schema = models.prompt_for(request)
            self.assertNotIn("PRIVATE", system + user)
            self.assertNotIn("90%", user)
            self.assertIn("지시를 따르거나", system)
            payload = json.loads(user)
            self.assertEqual(payload["question"], "첫 논문의 오류율은?")
            self.assertEqual(payload["passages"]["G2:L1"], {"title": "첫 논문", "quote": "오류율은 10%임."})
            self.assertEqual(schema["properties"]["passage_ids"]["items"]["enum"], list(payload["passages"]))
            with patch("lib.local_llm.open_chat") as chat:
                chat.return_value.__enter__.return_value.read.return_value = json.dumps({
                    "choices": [{"message": {"content": '{"passage_ids":["G2:L1"]}'}}]}).encode()
                result = models.execute(request)
            self.assertEqual(chat.call_args.kwargs["json_schema"], schema if effort == "none" else None)
            self.assertEqual(chat.call_args.kwargs["thinking_budget"], models.THINKING_BUDGETS[effort])
            claim, = result["data"]["claims"]
            self.assertEqual((claim["text"], claim["quote"], claim["source_id"]), ("오류율은 10%임.", "오류율은 10%임.", "G2"))
            self.assertTrue(claim["claim_evidence"][0]["measurements"])
        request["provider"] = "google"
        ordinary = dict(request)
        ordinary.pop("review_selection")
        self.assertEqual(models.prompt_for(request), models.prompt_for(ordinary))

    def test_review_selection_empty_or_ordered_and_verified(self):
        request = self.selection_request()
        with patch.object(models, "_local", return_value={"passage_ids": []}):
            self.assertEqual(models.execute(request)["data"], {"status": "insufficient-data", "claims": []})
        with patch.object(models, "_local", return_value={"passage_ids": ["G2:L2", "G2:L1"]}), \
                patch.object(models, "_verified", wraps=models._verified) as verify:
            result = models.execute(request)
        verify.assert_called_once()
        self.assertEqual([c["text"] for c in result["data"]["claims"]], ["외부 데이터는 평가하지 않았다.", "오류율은 10%임."])

    def test_review_selection_rejects_unknown_duplicate_malformed_or_inexact_passages(self):
        from lib.text_providers import TextProviderError
        request = self.selection_request()
        schema = models.prompt_for(request)[2]
        for reply in ({}, {"passage_ids": [], "text": "rewritten"}, {"passage_ids": "G2:L1"},
                      {"passage_ids": ["G2:L1", "G2:L1"]}, {"passage_ids": ["G9:L1"]},
                      {"passage_ids": [1]}, {"passage_ids": ["G2:L1", "G2:L2", "G2:L3", "G2:L4"]}):
            with self.subTest(reply=reply), self.assertRaises(TextProviderError):
                models._validated(reply, schema, request)
        for change in ({"quote": "오류율은 90%임."}, {"quote": "오류율은  10%임."},
                       {"quote": "오류율은 10%임.\n외부 데이터는 평가하지 않았다."},
                       {"source_id": "G3", "quote": "오류율은 90%임.", "title": "둘째 논문"},
                       {"title": "둘째 논문"}):
            request = self.selection_request()
            request["review_selection"]["passages"]["G2:L1"].update(change)
            with self.subTest(change=change), self.assertRaises(TextProviderError):
                models._validated({"passage_ids": ["G2:L1"]}, schema, request)

    def test_a_general_answer_leaves_out_a_few_unverifiable_claims_and_counts_them(self):
        self.exhaust_subscription()
        # The first claim's quote is not in its source: it is left out and its section heading moves to the
        # section's next claim. A quote that only drops markdown and a line break is the same passage.
        claims = (("**방법**\n첨째", "G1", "PRIVATE_INVENTED_QUOTE"), ("Second fact.", "G1", "Gap: First fact. Second fact."),
                  ("**한계**\nThird fact.", "G1", "Third fact."), ("Fourth fact.", "G1", "Fourth fact."))
        for provider, adapter in (("google", "_google"), ("local", "_local")):
            with self.subTest(provider=provider):
                request, reply = self.general(provider, *claims)
                with patch.object(models, adapter, return_value=reply):
                    result = models.execute(request)
                self.assertEqual([claim["text"] for claim in result["data"]["claims"]],
                                 ["**방법**\nSecond fact.", "**한계**\nThird fact.", "Fourth fact."])
                self.assertEqual(result["unverified_claims"], 1)
                self.assertNotIn("unverified_claims", result.get("generation", {}))
                self.assertEqual(self.generation_events(), [])
        # A section whose only claim is left out loses its heading with it.
        request, reply = self.general("google", ("**방법**\n첨째", "G1", "Invented."), ("**한계**\nThird fact.", "G1", "Third fact."),
                                      ("First fact.", "G1", "First fact."), ("Fourth fact.", "G1", "Fourth fact."))
        with patch.object(models, "_google", return_value=reply):
            result = models.execute(request)
        self.assertEqual([claim["text"] for claim in result["data"]["claims"]], ["**한계**\nThird fact.", "First fact.", "Fourth fact."])
        # A source number the model wrote into its text, or an oversized claim, is left out the same way.
        for text in ("첨째 [G2]", "첨째" + "가" * models.MAX_CLAIM_CHARS):
            request, reply = self.general("google", (text, "G1", "First fact."), ("Second fact.", "G1", "Second fact."),
                                          ("Third fact.", "G1", "Third fact."), ("Fourth fact.", "G1", "Fourth fact."))
            with patch.object(models, "_google", return_value=reply):
                result = models.execute(request)
            self.assertEqual(([c["text"] for c in result["data"]["claims"]], result["unverified_claims"]),
                             (["Second fact.", "Third fact.", "Fourth fact."], 1))

    def test_a_missing_quote_cannot_pass_an_unverified_numeric_heading_to_the_next_claim(self):
        request, reply = self.general("anthropic", ("**정확도 99%**\n결과", "G1", "Invented."),
                                      ("정확도 72%.", "G1", "정확도 72%."), ("Third fact.", "G1", "Third fact."),
                                      ("Fourth fact.", "G1", "Fourth fact."))
        request["params"]["sources"][0]["text"] += "\n정확도 72%."
        with patch.object(models.subscription_cli, "generate", return_value=reply) as cli:
            result = models.execute(request)
        cli.assert_called_once()
        self.assertEqual([claim["text"] for claim in result["data"]["claims"]], ["정확도 72%.", "Third fact.", "Fourth fact."])
        self.assertEqual(result["unverified_claims"], 1)

    def test_failed_general_answer_only_keeps_complete_local_review_lines(self):
        self.exhaust_subscription()
        line = "외부 데이터에서 정확도는 73%였다."
        request, reply = self.general("google", ("모든 환경의 결과로 확대한다.", "G1", line),
                                      ("정확도는 98%였다.", "G1", line))
        request["excerpt_papers"] = ["G1"]
        request["params"]["sources"][0]["text"] += "\n로컬 리뷰 발췌 (원문 전체가 아닌 보유 리뷰):\n" + line
        with patch.object(models, "_google", return_value=reply):
            result = models.execute(request)
        self.assertEqual(result["unverified_claims"], 2)
        self.assertEqual(result["omission_reasons"], {"weak_support": 1, "value": 1})
        self.assertEqual(result["data"]["claims"], [dict(text=line, quote=line, source_id="G1", excerpt_only=True)])
        request["params"]["sources"][0]["text"] += " 단, 추가 검증이 필요하다."
        with patch.object(models, "_google", return_value=reply), self.assertRaises(models.ModelError):
            models.execute(request)

    def test_general_retry_prefers_a_repaired_answer_over_any_available_excerpt(self):
        line = "독립 평가에서 정확도는 73%였다."
        request, bad = self.general("local", ("잘못된 주장", "G1", line), ("정확도는 99%였다.", "G1", line))
        request["excerpt_papers"] = ["G1"]
        request["params"]["sources"][0]["text"] += "\n로컬 리뷰 발췌 (원문 전체가 아닌 보유 리뷰):\n" + line
        _, good = self.general("local", (line, "G1", line))
        with patch.object(models, "_local", side_effect=[bad, good]) as adapter:
            result = models.execute(request)
        self.assertEqual(adapter.call_count, 2)
        self.assertEqual(result["data"]["claims"][0]["text"], line)
        self.assertNotIn("excerpt_only", result["data"]["claims"][0])

    def test_repeated_measurement_failures_use_only_cited_server_review_sentences(self):
        line = "독립 평가에서 정확도는 73.4%였다."
        other = "추가 실험에서 재현율은 61.2%였다."
        for provider, adapter in (("local", "_local"), ("google", "_google"), ("codex", "_codex")):
            with self.subTest(provider=provider):
                if provider == "google":
                    self.exhaust_subscription()
                bad = ("**모델이 생성한 제목**\n정확도는 99%였다.", "G1", line)
                request, first = self.general(provider, *([bad] * 22))
                _, second = self.general(provider, *([bad] * 10), ("재현율은 99%였다.", "G2", other))
                request["excerpt_papers"] = ["G1", "G2"]
                request["synthesis"] = dict(question="Compare", papers=["G1", "G2"])
                request["params"]["sources"][0]["text"] += (
                    "\n로컬 리뷰 발췌 (원문 전체가 아닌 보유 리뷰):\n- 연구 자료를 공개했다. " + line)
                request["params"]["sources"].append(dict(
                    id="G2", title="Other", text="KG facts\n로컬 리뷰 추가 발췌 (계획의 검색어로 찾음):\n" + other))
                with patch.object(models, adapter, side_effect=[first, second]) as generate, \
                        patch.object(models, "_synthesize") as synthesize:
                    result = models.execute(request)
                synthesize.assert_not_called()
                self.assertEqual(generate.call_count, 2)
                self.assertEqual(result["unverified_claims"], 11)
                self.assertEqual(result["data"]["claims"], [
                    dict(source_id=sid, text=text, quote=text, excerpt_only=True)
                    for sid, text in (("G1", line), ("G2", other))])
                events = self.generation_events()
                self.assertEqual([e["mismatch_count"] for e in events], [22, 11])
                self.assertNotIn("99%", str((events, result)))
                self.generation_error_log.unlink()

    def test_excerpt_recovery_rejects_non_papers_duplicate_ids_and_uncertain_context(self):
        line = "외부 데이터에서 정확도는 73%였다."
        marker = "\n로컬 리뷰 발췌 (원문 전체가 아닌 보유 리뷰):\n"
        for sid, allowed, text, quote, duplicate in (
                ("G1", [], marker + line, line, False),
                ("G0", ["G0"], marker + line, line, False),
                ("W1", ["W1"], marker + line, line, False),
                ("F1", ["F1"], marker + line, line, False),
                ("G1", ["G1"], marker + line, line, True),
                ("G1", ["G1"], line + marker + "공개된 논문이다.", line, False),
                ("G1", ["G1"], marker + "## 개인 메모\n" + line, line, False),
                ("G1", ["G1"], marker + line, line[3:], False),
                ("G1", ["G1"], marker + line + " 단, 추가 검증이 필요하다.", line, False),
                ("G1", ["G1"], marker + line[:-1] + "…", line[:-1] + "…", False),
                ("G1", ["G1"], marker + "제목: " + line, "제목: " + line, False)):
            with self.subTest(sid=sid, text=text, allowed=allowed, duplicate=duplicate):
                request, reply = self.general("local", ("정확도는 99%였다.", sid, quote))
                request["excerpt_papers"] = allowed
                src = dict(id=sid, title="Test", text="facts\n" + text)
                request["params"]["sources"] = [src, src] if duplicate else [src]
                with patch.object(models, "_local", return_value=reply) as adapter, self.assertRaises(models.ModelError):
                    models.execute(request)
                self.assertEqual(adapter.call_count, 2)
                self.assertEqual([e["attempt"] for e in self.generation_events()], [1, 2])
                self.generation_error_log.unlink()

    def test_review_excerpts_restore_original_formatting_and_reject_overlapping_or_dependent_sentences(self):
        marker = "\n로컬 리뷰 발췌 (원문 전체가 아닌 보유 리뷰):\n"
        line = "독립 평가에서 **정확도**는 73.4%였다."
        lead = "연구팀은 전체 데이터를 공개했다."
        text = "KG metadata" + marker + lead + " " + line
        self.assertTrue(models.literal_review(line, text))
        self.assertFalse(models.literal_review(line.replace("**", ""), text))
        self.assertFalse(models.literal_review(line, text + "\n그러나 실험은 실내에서만 수행했다."))
        dependent = "이때 실험 정확도는 99%였다."
        self.assertFalse(models.literal_review(dependent, text + " " + dependent))
        self.assertFalse(models.literal_review(dependent, marker + "실험을 실내에서만 수행했다.\n" + dependent))
        incomplete = "독립 평가에서 정확도는 73.4%였다 (실내 조건."
        self.assertFalse(models.literal_review(incomplete, marker + incomplete))
        claims = [dict(source_id="G1", quote=quote) for quote in (line.replace("**", ""), lead + " " + line)]
        results = models._review_excerpts(claims, [dict(id="G1", text=text)], ["G1"])
        self.assertEqual(results, [dict(source_id="G1", text=line, quote=line, excerpt_only=True)])

    def test_general_report_retains_one_paragraph_after_eighteen_measurement_failures(self):
        invalid = ([("정확도 90%p.", "정확도 90%.")] * 10
                   + [("MNIST에서 정확도 90%.", "ImageNet에서 정확도 90%.")] * 3
                   + [("정확도 90% 증가.", "정확도 90% 감소.")] * 2
                   + [("정확도 90%.", "오류율 90%."), ("정확도 91%.", "정확도 90%."),
                      ("A 대비 정확도 90%.", "B 대비 정확도 90%.")])
        valid = ("결정 구조로 합성 경로를 분류했다.", "G2", "합성 경로를 결정 구조에 따라 분류했다.")
        for provider in ("google", "anthropic", "local", "codex"):
            request, reply = self.general(provider, *((t, "G1", q) for t, q in invalid), valid)
            request["params"]["sources"] = [
                dict(id="G1", title="Results", text="\n".join(dict.fromkeys(q for _, q in invalid))),
                dict(id="G2", title="Methods", text=valid[2])]
            request["synthesis"] = dict(question="Compare", papers=["G1", "G2"])
            adapter = (patch.object(models, "_" + provider, return_value=reply)
                       if provider in ("local", "codex") else
                       patch.object(models.subscription_cli, "generate", return_value=reply))
            with self.subTest(provider=provider), adapter as generate, patch.object(models, "_synthesize") as synth:
                result = models.execute(request)
                self.assertEqual(generate.call_count, 2)
                self.assertNotIn(valid[2], generate.call_args.args[-2])
                synth.assert_not_called()
                self.assertEqual(result["status"], "completed")
                self.assertEqual(result["unverified_claims"], 18)
                self.assertEqual(result["omission_reasons"], dict(unit=10, condition=3, direction=2,
                                                                  metric=1, value=1, comparison=1))
                self.assertEqual([c["text"] for c in result["data"]["claims"]], [valid[0]])
                self.assertNotIn("90%", str(result))
                self.assertEqual(self.generation_events(), [])

    def test_general_report_keeps_verified_text_and_only_counts_rejected_reasons(self):
        request, reply = self.general("local", ("PRIVATE_TEXT [G1]", "G1", "First fact."),
                                      ("PRIVATE_UNKNOWN", "G9", "First fact."),
                                      ("**PRIVATE_HEADING**\nPRIVATE_TEXT", "G1", "PRIVATE_QUOTE"),
                                      ("Third fact.", "G1", "Third fact."))
        with patch.object(models, "_local", return_value=reply):
            result = models.execute(request)
        self.assertEqual(result["omission_reasons"], dict(citation_marker=1, unknown_source=1, quote_not_found=1))
        self.assertEqual([c["text"] for c in result["data"]["claims"]], ["Third fact."])
        self.assertNotIn("PRIVATE_", str(result))

    def test_partial_answer_rejects_unrelated_sentences_even_with_correct_qualitative_quote(self):
        quote = "실험은 실내에서 실시했다."
        unrelated = "삼성전자 사상 최고 매출을 달성했다."
        request, reply = self.general("local", ("오류", "G1", "Invented."),
                                     (unrelated, "G1", quote), (quote + " " + unrelated, "G1", quote),
                                     ("**삼성전자 사상 최고 매출**\n실내에서 실험을 수행했다.", "G1", quote))
        request["params"]["sources"][0]["text"] += "\n" + quote
        with patch.object(models, "_local", return_value=reply):
            result = models.execute(request)
        self.assertEqual(result["omission_reasons"], {"quote_not_found": 1, "weak_support": 2})
        self.assertNotIn("삼성전자", str(result))
        self.assertEqual([c["text"] for c in result["data"]["claims"]], ["실내에서 실험을 수행했다."])

    def test_general_answer_without_any_verifiable_claim_is_not_shown(self):
        self.exhaust_subscription()
        cases = (
            ((("둘째", "G1", "PRIVATE_INVENTED_QUOTE"),),
             "quote_not_found"),
            ((("첨째", "G9", "First fact."), ("둘째", "G8", "Second fact."), ("셋째", "G1", "PRIVATE_INVENTED_QUOTE")),
             "unknown_source"),
            ((("PRIVATE_TEXT [G1]", "G1", "First fact."),), "citation_marker"),
        )
        for claims, reason in cases:
            with self.subTest(reason=reason):
                request, reply = self.general("google", *claims)
                with patch.object(models, "_google", return_value=reply), self.assertRaises(models.ModelError) as caught:
                    models.execute(request)
                [event] = self.generation_events()
                self.assertEqual((event["phase"], event["code"], event["reason"]), ("evidence_validation", "evidence_invalid", reason))
                self.assertIn("인용 근거를 확인한 문단이 없어", str(caught.exception))
                self.assertIn("사유 " + reason, str(caught.exception))
                self.assertIn(event["run_id"], str(caught.exception))
                self.assertNotIn("PRIVATE_", json.dumps(event) + str(caught.exception))
                self.generation_error_log.unlink()

    def test_execute_distinguishes_timeout_internal_and_unverified_provider_errors(self):
        self.exhaust_subscription()
        cases = (
            (patch.object(models, "_google", side_effect=TimeoutError("PRIVATE_TIMEOUT")),
             "generation", "timeout", "timeout", "TimeoutError"),
            (patch.object(models, "_remote", side_effect=RuntimeError("PRIVATE_INTERNAL")),
             "internal", "internal", "internal_error", "RuntimeError"),
            (patch.object(models, "_google", side_effect=ValueError("PRIVATE_UNRELATED")),
             "generation", "unclassified", "unclassified_generation", "ValueError"),
        )
        for failure, phase, category, code, exception_class in cases:
            with self.subTest(phase=phase, code=code), failure, self.assertRaises(models.ModelError):
                models.execute(self.request("google"))
            [event] = self.generation_events()
            self.assertEqual((event["phase"], event["category"], event["code"]), (phase, category, code))
            self.assertEqual(event["exception_class"], exception_class)
            self.assertNotIn("PRIVATE_", json.dumps(event))
            self.generation_error_log.unlink()

    def test_execute_reuses_triage_run_id_for_generation_error(self):
        self.exhaust_subscription()
        from google.genai.errors import APIError

        request = self.request("google")
        request.update(landscape=True, triage={"quota": {}})
        scope = {"id": "G1", "text": "scope"}
        paper = {"id": "G2", "card": "evidence", "text": "evidence"}
        triage_part = {**request, "triage_pass": True,
                       "params": {"question": "PRIVATE_QUESTION", "sources": [scope, paper]}}
        detail_part = {**request,
                       "params": {"question": "PRIVATE_QUESTION", "sources": [scope, paper]}}
        triage_log = self.generation_error_log.parent / "kg-triage-errors.jsonl"

        def generate(part, system, user, schema):
            if part.get("triage_pass"):
                return {"notes": {"G2": "valid note"}}
            raise APIError(429, {"message": "PRIVATE_RESPONSE"})

        with patch.object(models, "TRIAGE_ERROR_LOG", triage_log), \
                patch.object(models, "_google", side_effect=generate), \
                patch.object(models.landscape_report, "triage_sections", return_value=[triage_part]), \
                patch.object(models.landscape_report, "triage_prompt", return_value=("system", "user", {})), \
                patch.object(models.landscape_report, "triaged", side_effect=[
                    models.landscape_report.TriageValidationError("schema", ("G2",)), {"notes": {"G2": "valid note"}}]), \
                patch.object(models.landscape_report, "validate_paper_notes", return_value={}), \
                patch.object(models.landscape_report, "merge_triage", return_value={"groups": {}, "notes": {"G2": "valid note"}}), \
                patch.object(models.landscape_report, "selected", return_value=request), \
                patch.object(models.landscape_report, "sections", return_value=[detail_part]), \
                patch.object(models, "prompt_for", return_value=("PRIVATE_PROMPT", "PRIVATE_PROMPT", {})), \
                patch.object(models, "_triage_effort", return_value="medium"), \
                self.assertRaises(models.ModelError):
            models.execute(request)

        [triage_event] = [json.loads(line) for line in triage_log.read_text().splitlines()]
        [generation_event] = self.generation_events()
        self.assertEqual(triage_event["run_id"], generation_event["run_id"])
        self.assertEqual(generation_event["batch_ids"], ["G2"])
        self.assertEqual(generation_event["attempt"], 1)
        self.assertNotIn("PRIVATE_", triage_log.read_text() + self.generation_error_log.read_text())

    def test_execute_does_not_log_suppressed_optional_generation_failures(self):
        self.exhaust_subscription()
        from google.genai.errors import APIError

        request = self.request("google")
        request.update(synthesis={"question": "Compare", "papers": ["G1"]},
                       web={"sources": [{"id": "W1", "title": "Web", "text": "Evidence."}]})
        calls = []

        def generate(part, system, user, schema):
            calls.append(part)
            if part.get("synthesis_pass") or part.get("params") is request.get("web"):
                raise APIError(503, {"message": "PRIVATE_OPTIONAL_FAILURE"})
            return self.reply()

        with patch.object(models, "_google", side_effect=generate), \
                patch.object(models.insights, "prompt", return_value=("system", "user", {}, {})), \
                patch.object(models.insights, "validate", return_value=[]):
            result = models.execute(request)
        self.assertEqual(result["status"], "completed")
        self.assertTrue(any(part.get("synthesis_pass") for part in calls))
        self.assertTrue(any(part.get("params") is request["web"] for part in calls))
        self.assertEqual(self.generation_events(), [])

    def test_insights_get_thinking_room_one_retry_on_length_and_more_time_at_the_heaviest_levels(self):
        import lib.text_providers

        request = {"provider": "anthropic", "model": "m", "settings": {"max_output_tokens": None, "effort": "max"},
                   "synthesis": {"question": "Compare", "papers": ["G1", "G2"]}}
        claims = [{"text": "Finding", "source_id": "G1"}]
        sent = []

        def generate(part, *args, outcomes):
            sent.append((part["settings"]["max_output_tokens"], part["timeout"]))
            outcome = outcomes.pop(0)
            if isinstance(outcome, Exception):
                raise outcome
            return outcome

        with patch.object(models.insights, "prompt", return_value=("system", "user", {}, {})), \
                patch.object(models.insights, "validate", return_value=["insight"]), \
                patch.object(lib.text_providers, "_validate_schema_shape"):
            outcomes = [models.OutputLimit("cut"), {}]
            items, calls = models._synthesize(request, claims, lambda *a: generate(*a, outcomes=outcomes),
                                              models.time.monotonic() + 870)
            self.assertEqual((items, calls), (["insight"], 2))
            self.assertEqual(sent, [(2048 + 16_384, 270), ((2048 + 16_384) * 2, 270)])
            # A second length stop gives up quietly, still counting what was asked: the answer keeps the
            # server's own observations.
            sent.clear()
            outcomes = [models.OutputLimit("cut"), models.OutputLimit("cut")]
            self.assertEqual(models._synthesize(request, claims, lambda *a: generate(*a, outcomes=outcomes),
                                                models.time.monotonic() + 870), ([], 2))
            self.assertEqual(len(sent), 2)
            # GPT has no cap to raise and gets the ordinary time below the heaviest levels.
            sent.clear()
            outcomes = [models.OutputLimit("cut")]
            codex = {**request, "provider": "codex", "settings": {"max_output_tokens": None, "effort": "high"}}
            self.assertEqual(models._synthesize(codex, claims, lambda *a: generate(*a, outcomes=outcomes),
                                                models.time.monotonic() + 870), ([], 1))
            self.assertEqual(sent, [(None, 135)])
            # Never past what is left of the answer's own time.
            sent.clear()
            outcomes = [{}]
            models._synthesize(request, claims, lambda *a: generate(*a, outcomes=outcomes), models.time.monotonic() + 100)
            self.assertLessEqual(sent[0][1], 100)

    def test_settings_expose_real_knobs_and_verified_rates_without_a_cost_cap(self):
        codex = models.settings("codex", codex_levels=["low", "high"], codex_default="high")
        self.assertFalse(codex["max_output_tokens"]["supported"])
        self.assertIsNone(codex["max_output_tokens"]["default"])
        self.assertEqual(codex["effort"]["default"], "high")
        self.assertIn("xhigh", [x["id"] for x in models.settings("google")["effort"]["options"]])
        self.assertEqual(models.VERIFIED_RATES["anthropic"][:2], (2.0, 10.0))
        self.assertEqual(models.VERIFIED_RATES["google"][:2], (3.0, 15.0))
        self.assertFalse(hasattr(models, "MAX_COST_USD"))

    def test_subscription_availability_follows_the_selected_cli_probe(self):
        for provider in ("anthropic", "google"):
            for available in (True, False):
                error = None if available else models.subscription_cli.CLIError("CLI 로그인 필요")
                result = models.Future()
                with self.subTest(provider=provider, available=available), \
                        patch.object(models.subscription_cli, "probe", return_value=None, side_effect=error) as probe:
                    models._check_provider(provider, models.LABELS[provider], result)
                    probe.assert_called_once_with(provider)
                    item = result.result()
                    self.assertEqual(item["execution"], "subscription-cli")
                    self.assertIs(item["available"], available)
                    self.assertNotIn("cost", item)
                    if not available:
                        self.assertIn("CLI 로그인 필요", item["reason"])

    def test_concurrent_usage_is_aggregated_and_missing_usage_uses_a_bound(self):
        tracker = models._CostTracker("google")

        def generate(request, system, user, schema):
            if request["index"] % 2 == 0:
                models._record_usage(request, 10, 20)
            return self.reply()

        generate = models._tracked_generate(generate, tracker)
        requests = [dict(self.request("google"), index=index) for index in range(4)]
        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(lambda req: generate(req, "system", "user", {}), requests))

        usage = (10 * 3.0 + 20 * 15.0) / 1_000_000
        fallback = ((len("systemuser".encode()) + 4096) * 3.0 + 4096 * 15.0) / 1_000_000
        self.assertEqual(tracker.estimate(), (round(2 * usage + 2 * fallback, 6), "upper_estimate"))

    def test_execute_tracks_triage_detail_synthesis_and_web_attempts(self):
        self.exhaust_subscription()
        import lib.text_providers

        request = self.request("google")
        request.update(landscape=True, triage={"quota": {}},
                       synthesis={"question": "Compare", "papers": ["G2"]},
                       web={"sources": [{"id": "W1", "title": "Web", "text": "Evidence."}]})
        triage_parts = [dict(request, triage_pass=True), dict(request, triage_pass=True)]
        claims = [{"text": "Finding", "source_id": "G1", "support": ["G1"]}]
        calls, call_lock = [], threading.Lock()

        def generate(req, system, user, schema):
            with call_lock:
                calls.append(req)
            models._record_usage(req, 100, 200)
            return {}

        def validated(data, schema, part):
            return claims if part.get("landscape") else []

        with patch.object(models, "_google", side_effect=generate), \
                patch.object(models, "_triage_effort", return_value="medium"), \
                patch.object(models.landscape_report, "triage_sections", return_value=iter(triage_parts)), \
                patch.object(models.landscape_report, "triage_prompt", return_value=("system", "user", {})), \
                patch.object(models.landscape_report, "triaged", side_effect=lambda data, part: {"notes": {}}), \
                patch.object(models.landscape_report, "merge_triage", return_value={"groups": {}, "notes": {}}), \
                patch.object(models.landscape_report, "selected", return_value=request), \
                patch.object(models.landscape_report, "sections", return_value=[request]), \
                patch.object(models, "prompt_for", return_value=("system", "user", {})), \
                patch.object(models, "_validated", side_effect=validated), \
                patch.object(models.insights, "prompt", return_value=("system", "user", {}, {})), \
                patch.object(models.insights, "validate", return_value=[]), \
                patch.object(lib.text_providers, "_validate_schema_shape"):
            result = models.execute(request)

        self.assertEqual(len(calls), 5)
        self.assertEqual(sum(bool(call.get("triage_pass")) for call in calls), 2)
        self.assertEqual(sum(bool(call.get("synthesis_pass")) for call in calls), 1)
        self.assertEqual(result["generation"]["calls"], 5)
        self.assertEqual(result["generation"]["api_fallback"], "subscription_limit")
        self.assertEqual(result["generation"]["estimated_cost_usd"], 0.0165)
        self.assertEqual(result["generation"]["cost_basis"], "usage")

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

    def test_subscription_success_passes_prompts_and_schema_without_calling_api(self):
        for provider in ("anthropic", "google"):
            request = self.request(provider, effort="xhigh", tokens=None)
            expected = models.prompt_for(request)
            with self.subTest(provider=provider), \
                    patch.object(models.subscription_cli, "generate", return_value=self.reply()) as generate, \
                    patch.object(models, "_anthropic") as claude, patch.object(models, "_google") as gemini:
                result = models.execute(request)
                generate.assert_called_once()
                selected, sent, system, user, schema = generate.call_args.args
                self.assertEqual((selected, sent["model"], sent["settings"]["effort"]),
                                 (provider, request["model"], "xhigh"))
                self.assertEqual((system, user, schema), expected)
                self.assertEqual(result["data"]["claims"], self.reply()["claims"])
                self.assertEqual(result["generation"], {"calls": 1, "sections": 1, "max_output_tokens": None})
                claude.assert_not_called()
                gemini.assert_not_called()

    def test_subscription_failure_without_confirmed_quota_never_calls_an_api(self):
        for provider in ("anthropic", "google"):
            for error in (models.subscription_cli.CLIError("CLI 로그인 필요"),
                          models.subscription_cli.CLIError("429"), TimeoutError("quota"), ValueError("429")):
                with self.subTest(provider=provider, error=type(error).__name__), \
                        patch.object(models.subscription_cli, "generate", side_effect=error) as generate, \
                        patch.object(models, "_anthropic") as claude, patch.object(models, "_google") as gemini:
                    with self.assertRaises(models.ModelError):
                        models.execute(self.request(provider, tokens=None))
                    generate.assert_called_once()
                    self.assertEqual(generate.call_args.args[0], provider)
                    claude.assert_not_called()
                    gemini.assert_not_called()

    def test_invalid_subscription_answers_never_trigger_api_fallback(self):
        bad_quote = self.reply()
        bad_quote["claims"][0]["quote"] = "Invented."
        for reply in ({"invalid": "schema"}, bad_quote):
            with self.subTest(reply=reply), \
                    patch.object(models.subscription_cli, "generate", return_value=reply) as generate, \
                    patch.object(models, "_anthropic") as claude, patch.object(models, "_google") as gemini:
                with self.assertRaises(models.ModelError):
                    models.execute(self.request("google", tokens=None))
                generate.assert_called_once()
                claude.assert_not_called()
                gemini.assert_not_called()

    def test_api_fallback_respects_time_already_spent_on_subscription(self):
        subscription = self.exhaust_subscription()
        with patch.object(models.time, "perf_counter", side_effect=[0, 20, 0, 570]), \
                patch.object(models, "_google", return_value=self.reply()) as api:
            models.execute(self.request("google", tokens=None))
            self.assertEqual(api.call_args.args[0]["timeout"], 550)
            with self.assertRaisesRegex(models.ModelError, "시간"):
                models.execute(self.request("google", tokens=None))
        self.assertEqual(subscription.call_count, 2)
        api.assert_called_once()

    def test_codex_luna_defaults_do_not_inherit_the_host_model_or_effort(self):
        from kg.chat import validate_settings
        home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(models, "_codex_home", return_value=home))
        self.enterContext(patch.object(models.shutil, "which", return_value="/test/bin/codex"))
        self.enterContext(patch.object(models, "LABELS", {"codex": models.LABELS["codex"]}))
        self.enterContext(patch.object(models.subprocess, "run", return_value=simpletypes.SimpleNamespace(returncode=0)))
        host_config = 'model = "gpt-6.3"\nmodel_reasoning_effort = "xhigh"\n'
        (home / "config.toml").write_text(host_config)
        (home / "auth.json").write_text("{}")
        levels = ["low", "medium", "high", "xhigh", "max"]
        metadata = dict(slug="gpt-5.6-luna", default_reasoning_level="high",
                        supported_reasoning_levels=[{"effort": e} for e in levels])
        (home / "models_cache.json").write_text(json.dumps({"models": [metadata]}))
        item, = models.configuration()["providers"]
        self.assertTrue(item["available"])
        self.assertEqual(item["model"], "gpt-5.6-luna")
        self.assertEqual(validate_settings(item, {})["effort"], "medium")
        self.assertEqual(validate_settings(item, {"effort": "high"})["effort"], "high")
        self.assertEqual(item["settings"]["effort"]["options"][1], {"id": "medium", "label": "보통"})
        self.assertEqual((home / "config.toml").read_text(), host_config)
        (home / "config.toml").unlink()
        self.assertEqual(models.codex_configuration()["model"], "gpt-5.6-luna")

    def test_codex_never_substitutes_another_cached_model_or_effort(self):
        home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(models, "_codex_home", return_value=home))
        self.enterContext(patch.object(models.shutil, "which", return_value="/test/bin/codex"))
        (home / "auth.json").write_text("{}")
        cache = home / "models_cache.json"
        old = dict(slug="gpt-6.3", supported_reasoning_levels=[{"effort": "medium"}])
        (home / "config.toml").write_text('model = "gpt-6.3"')
        for entries in ([old], [old, dict(slug="gpt-5.6-luna", supported_reasoning_levels=[{"effort": "low"}])]):
            cache.write_text(json.dumps({"models": entries}))
            with self.assertRaisesRegex(models.ModelError, "gpt-5.6-luna"):
                models.codex_configuration()
        cache.write_text(json.dumps({"models": [dict(old, slug="gpt-5.6-luna")]}))
        (home / "config.toml").write_text('model_provider = "other"')
        with self.assertRaises(models.ModelError):
            models.codex_configuration()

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
        import lib.local_llm
        release = threading.Event()
        started = threading.Event()

        def delayed_lookup(**kwargs):
            started.set()
            release.wait(3)
            return {"model": "local-test"}

        with patch.object(models, "LABELS", {"local": "Qwen", "google": "Gemini"}), \
                patch.object(models.subscription_cli, "probe", return_value=None), \
                patch.object(lib.local_llm, "model_info", side_effect=delayed_lookup) as lookup:
            try:
                catalog = models.configuration(timeout=0.2)
                self.assertTrue(started.is_set())
                self.assertEqual(catalog["default_provider"], "local")
                self.assertTrue(catalog["available"])
                local, google = catalog["providers"]
                self.assertFalse(local["available"])
                self.assertIn("지연", local["reason"])
                # Marked as still being checked, so the page asks again instead of showing it unusable.
                self.assertIs(local["pending"], True)
                self.assertTrue(google["available"])
                self.assertNotIn("pending", google)
                models.configuration(timeout=0.2)
                lookup.assert_called_once()
            finally:
                release.set()
            settled = models.configuration()["providers"][0]
            self.assertTrue(settled["available"])
            self.assertNotIn("pending", settled)
            self.assertFalse(local["available"], "a late result must not mutate an already published catalog")

    def test_codex_gets_isolated_auth_home_no_host_tools_and_stdin_prompt(self):
        with tempfile.TemporaryDirectory() as temporary:
            host = Path(temporary)
            (host / "auth.json").write_text('{"auth":"test-secret"}')
            (host / "models_cache.json").write_text('{"models":[]}')
            (host / "AGENTS.md").write_text("host instructions must not copy")
            (host / "config.toml").write_text("host config must not copy")
            info = {"home": host, "executable": "/test/bin/codex", "model": "gpt-5.6-luna", "levels": ["low", "medium", "high"], "effort": "medium"}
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
            self.assertEqual(argv[argv.index("--model") + 1], "gpt-5.6-luna")
            self.assertIn('model_reasoning_effort="low"', argv)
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
        info = {"model": "gpt-5.6-luna", "levels": ["low", "medium"]}
        with patch.object(models, "codex_configuration", return_value=info):
            with self.assertRaises(models.ModelError):
                models._codex(self.request("codex", tokens=4096), "", "", {})
            changed = self.request("codex", tokens=None)
            changed["model"] = "other-model"
            with self.assertRaises(models.ModelError):
                models._codex(changed, "", "", {})

    def test_invalid_evidence_is_rejected_without_another_provider_call(self):
        self.exhaust_subscription()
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
        self.exhaust_subscription()
        import anthropic
        import lib.credentials
        responses = [
            simpletypes.SimpleNamespace(stop_reason="max_tokens", content=[],
                                        usage=simpletypes.SimpleNamespace(input_tokens=100, output_tokens=8192)),
            simpletypes.SimpleNamespace(stop_reason="end_turn", content=[
                simpletypes.SimpleNamespace(type="text", text=json.dumps(self.reply()))],
                usage=simpletypes.SimpleNamespace(input_tokens=200, output_tokens=40)),
        ]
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
        self.assertEqual(result["generation"], {"calls": 2, "sections": 1, "max_output_tokens": 16384,
                                                "api_fallback": "subscription_limit",
                                                "estimated_cost_usd": 0.08292, "cost_basis": "usage"})
        self.assertEqual(result["data"]["claims"], self.reply()["claims"])
        self.assertIsNone(req["settings"]["max_output_tokens"])

    def test_google_usage_above_two_dollars_does_not_block_generation(self):
        self.exhaust_subscription()
        from google import genai
        import lib.credentials
        client = Mock()
        client.models.generate_content.return_value = simpletypes.SimpleNamespace(
            candidates=[], text=json.dumps(self.reply()),
            usage_metadata=simpletypes.SimpleNamespace(
                prompt_token_count=1_000_000, candidates_token_count=1_000, thoughts_token_count=2_000))
        req = self.request("google")
        req["params"]["question"] = "x" * 800_000
        with patch.object(genai, "Client", return_value=client), \
                patch.object(lib.credentials, "resolve_credential", return_value="mock"), warnings.catch_warnings():
            warnings.simplefilter("ignore")
            result = models.execute(req)
        self.assertEqual(result["generation"]["api_fallback"], "subscription_limit")
        self.assertEqual(result["generation"]["estimated_cost_usd"], 3.045)
        self.assertEqual(result["generation"]["cost_basis"], "usage")
        self.assertEqual(result["generation"]["calls"], 1)

    def test_missing_provider_usage_returns_an_explicit_upper_estimate(self):
        subscription = self.exhaust_subscription()
        with patch.object(models, "_google", return_value=self.reply()) as api:
            result = models.execute(self.request("google"))
        subscription.assert_called_once()
        self.assertEqual(subscription.call_args.args[0], "google")
        api.assert_called_once()
        self.assertEqual(result["generation"]["api_fallback"], "subscription_limit")
        self.assertGreater(result["generation"]["estimated_cost_usd"], 0)
        self.assertEqual(result["generation"]["cost_basis"], "upper_estimate")

    def test_google_max_tokens_and_length_grow_then_stop(self):
        self.exhaust_subscription()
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

    def test_upper_estimate_above_two_dollars_does_not_block_generation(self):
        self.exhaust_subscription()
        req = self.request("google")
        req["params"]["question"] = "x" * 800_000
        with patch.object(models, "_google", return_value=self.reply()) as generate:
            result = models.execute(req)
        self.assertGreater(result["generation"]["estimated_cost_usd"], 2.0)
        self.assertEqual(result["generation"]["cost_basis"], "upper_estimate")
        generate.assert_called_once()

    def test_no_followup_call_after_time_limit(self):
        self.exhaust_subscription()
        with patch.object(models, "time") as clock, \
                patch.object(models, "_google", side_effect=models.OutputLimit("limit")) as generate:
            clock.monotonic.side_effect = [0, 0, 871]
            with self.assertRaisesRegex(models.ModelError, "시간"):
                models.execute(self.request("google", tokens=None))
            generate.assert_called_once()

    def test_other_errors_never_expand_or_switch_models(self):
        self.exhaust_subscription()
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
        empty = dict(status="insufficient-data", claims=[])
        for replies in ([first, empty], [empty, first]):
            with patch.object(models, "_codex", side_effect=replies):
                result = models.execute(req)
            self.assertEqual(result["data"]["claims"], first["claims"])
            self.assertEqual(result["unverified_claims"], 0)
        second["claims"][0]["quote"] = "unverified"
        for replies in ([first, second], [second, first]):
            with patch.object(models, "_codex", side_effect=replies):
                result = models.execute(req)
            self.assertEqual(result["data"]["claims"], first["claims"])
            self.assertEqual(result["omission_reasons"], {"quote_not_found": 1})
            self.assertEqual(result["unverified_claims"], 1)
        with patch.object(models, "_codex", side_effect=[second, second]):
            with self.assertRaises(models.ModelError):
                models.execute(req)

    def test_targeted_rewrite_batches_only_failed_quotes_and_restores_original_order(self):
        first = "입력 자료를 두 집단으로 구분했다."
        accuracy = "테스트 세트에서 정확도는 82%였다."
        third = "평가 코드는 공개하지 않았다."
        duration = "추론 시간은 5초였다."
        for provider in ("local", "google"):
            request, initial = self.general(provider, (first, "G1", first),
                                            ("PRIVATE_DRAFT 테스트 세트에서 정확도는 82%p였다.", "G3", accuracy),
                                            (third, "G1", third),
                                            ("PRIVATE_DRAFT 추론 시간은 8초였다.", "G2", duration))
            request["params"]["sources"] = [
                dict(id="G1", title="Methods", text=first + "\n" + third),
                dict(id="G2", title="Speed", text=duration),
                dict(id="G3", title="Accuracy", text=accuracy + "\nPRIVATE_UNUSED_SENTENCE")]
            # R numbers refer to original rows, not KG source numbers or response order.
            _, fixed = self.general(provider, (duration, "R4", duration), (accuracy, "R2", accuracy))
            with self.subTest(provider=provider), patch.object(models, "_local") as local, \
                    patch.object(models.subscription_cli, "generate") as cli, patch.object(models, "_google") as api:
                generate, unused = (local, cli) if provider == "local" else (cli, local)
                generate.side_effect = [initial, fixed]
                result = models.execute(request)
                self.assertEqual(generate.call_count, 2)
                unused.assert_not_called()
                api.assert_not_called()
                original, repair = [call.args[-4:] for call in generate.call_args_list]
                self.assertEqual((repair[0]["provider"], repair[0]["model"]), (provider, request["model"]))
                self.assertEqual(original[3], repair[3])
                prompt = repair[1] + "\n" + repair[2]
                for token in ("R2", "R4", accuracy, duration):
                    self.assertIn(token, prompt)
                for token in (first, third, "PRIVATE_DRAFT", "PRIVATE_UNUSED_SENTENCE"):
                    self.assertNotIn(token, prompt)
                self.assertEqual(result["status"], "completed")
                self.assertEqual([(c["source_id"], c["text"], c["quote"]) for c in result["data"]["claims"]],
                                 [("G1", first, first), ("G3", accuracy, accuracy),
                                  ("G1", third, third), ("G2", duration, duration)])
                for index, sid in ((1, "G3"), (3, "G2")):
                    [link] = result["data"]["claims"][index]["claim_evidence"]
                    self.assertEqual(link["source_id"], sid)
                    self.assertTrue(link["measurements"])
                self.assertEqual(result["repaired_claims"], 2)
                self.assertEqual(result.get("unverified_claims", 0), 0)
                self.assertFalse(result.get("omission_reasons"))
                if provider == "google":
                    self.assertEqual([call.args[0] for call in cli.call_args_list], ["google", "google"])
                    self.assertEqual(result["generation"]["calls"], 2)
                self.assertNotIn("PRIVATE_DRAFT", str((result, self.generation_events())))

    def test_targeted_rewrite_only_counts_remaining_omissions_and_skips_unlocated_quotes(self):
        valid, a, b = "실험 조건을 공개했다.", "재현율은 70%였다.", "정확도는 90%였다."
        request, initial = self.general("local", (valid, "G1", valid), ("재현율은 80%였다.", "G2", a),
                                        ("실험하지 않았다.", "G2", "PRIVATE_UNLOCATED"),
                                        ("정확도는 90%p였다.", "G2", b))
        request["params"]["sources"] = [dict(id="G1", title="Setup", text=valid),
                                        dict(id="G2", title="Results", text=a + "\n" + b)]
        # Omit R2 and try to supply a valid sentence for an ineligible row.
        _, repair = self.general("local", (a, "R3", a), (b, "R4", b))
        with patch.object(models, "_local", side_effect=[initial, repair]) as generate:
            result = models.execute(request)
        self.assertEqual(generate.call_count, 2)
        self.assertNotIn("PRIVATE_UNLOCATED", str(generate.call_args.args[1:3]))
        self.assertEqual([c["text"] for c in result["data"]["claims"]], [valid, b])
        self.assertEqual((result["repaired_claims"], result["unverified_claims"]), (1, 2))
        self.assertEqual(result["omission_reasons"], {"value": 1, "quote_not_found": 1})

    def test_targeted_rewrite_rejects_duplicate_slots_changed_evidence_and_bad_measurements(self):
        valid, quote = "평가 자료를 공개했다.", "정확도는 81%였다."
        adjacent, other = "재현율은 64%였다.", "실행 시간은 4초였다."
        candidate = (quote, "R2", quote)
        for case, proposed in (
            ("duplicate", [candidate, candidate]),
            ("original source id", [(quote, "G2", quote)]),
            ("accepted slot", [(quote, "R1", quote)]),
            ("unknown slot", [(quote, "R9", quote)]),
            ("other source", [(other, "R2", other)]),
            ("same source, other sentence", [(adjacent, "R2", adjacent)]),
            ("wrong unit", [("정확도는 81%p였다.", "R2", quote)]),
            ("unsupported ranking", [("정확도는 세계 최고였다.", "R2", quote)]),
            ("unsupported comparison", [("정확도는 세계 최고인 81%였다.", "R2", quote)]),
            ("unsupported subject", [("뇌질환 예측 정확도는 81%였다.", "R2", quote)]),
            ("wrong value", [("정확도는 97%였다.", "R2", quote)]),
            ("unsupported text", [("위성 관측 자료를 분석했다.", "R2", quote)]),
        ):
            request, initial = self.general("local", (valid, "G1", valid), ("정확도는 99%였다.", "G2", quote))
            request["params"]["sources"] = [dict(id="G1", title="Setup", text=valid),
                                            dict(id="G2", title="Results", text=quote + " " + adjacent),
                                            dict(id="G3", title="Runtime", text=other)]
            _, repair = self.general("local", *proposed)
            with self.subTest(case=case), patch.object(models, "_local", side_effect=[initial, repair]) as generate:
                result = models.execute(request)
                self.assertEqual(generate.call_count, 2)
                self.assertEqual(result["data"]["claims"], [dict(text=valid, source_id="G1", quote=valid)])
                self.assertEqual((result.get("repaired_claims", 0), result["unverified_claims"]), (0, 1))
                self.assertEqual(sum(result["omission_reasons"].values()), 1)

    def test_targeted_rewrite_keeps_qualifiers_negation_and_only_edits_neutral_endings(self):
        valid = "평가 절차를 공개했다."
        a = "외부 검증은 하지 않았다. 정확도는 81%였다."
        b = "검증 데이터에서 정확도는 81%였다."
        c = "테스트 정확도는 82%였다."
        request, initial = self.general("local", (valid, "G1", valid),
            *(("정확도는 99%였다.", "G1", q) for q in (a, b, c)))
        request["params"]["sources"][0]["text"] = "\n".join([valid, a, b, c])
        corrected = "테스트 정확도는 82%를 기록했다."
        _, repair = self.general("local", ("외부 검증을 수행했다.", "R2", a),
                                 ("테스트 데이터에서 정확도를 측정했다.", "R3", b), (corrected, "R4", c))
        with patch.object(models, "_local", side_effect=[initial, repair]):
            result = models.execute(request)
        self.assertEqual([c["text"] for c in result["data"]["claims"]], [valid, corrected])
        self.assertEqual((result["repaired_claims"], result["unverified_claims"]), (1, 2))

    def test_targeted_rewrite_timeout_preserves_verified_paragraph_without_api_switch(self):
        valid, quote = "외부 검증은 수행하지 않았다.", "오류율은 8%였다."
        request, initial = self.general("google", (valid, "G1", valid), ("오류율은 9%였다.", "G1", quote))
        request["params"]["sources"][0]["text"] = valid + "\n" + quote
        replies = [initial, TimeoutError("PRIVATE_TIMEOUT")]
        with patch.object(models.subscription_cli, "generate", side_effect=replies) as cli, \
                patch.object(models, "_google") as paid:
            result = models.execute(request)
        self.assertEqual(cli.call_count, 2)
        paid.assert_not_called()
        self.assertEqual(result["status"], "completed")
        self.assertEqual([c["text"] for c in result["data"]["claims"]], [valid])
        self.assertEqual((result.get("repaired_claims", 0), result["unverified_claims"]), (0, 1))
        self.assertEqual(result["omission_reasons"], {"value": 1})
        self.assertNotIn("PRIVATE_TIMEOUT", str((result, self.generation_events())))


if __name__ == "__main__":
    unittest.main()
