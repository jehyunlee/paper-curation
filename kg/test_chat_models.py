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

from kg import chat_models as models


class AdapterTests(unittest.TestCase):
    def setUp(self):
        models._pipeline()
        logs = tempfile.TemporaryDirectory()
        self.addCleanup(logs.cleanup)
        self.generation_error_log = Path(logs.name) / "logs/kg-generation-errors.jsonl"
        self.enterContext(patch.object(models, "GENERATION_ERROR_LOG", self.generation_error_log))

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

    def test_execute_logs_allowlisted_sdk_status_and_safe_landscape_batch(self):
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

    def test_failed_landscape_validation_retry_is_bounded_and_deduplicated(self):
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
                with patch.object(models, "_google", return_value=reply), self.assertRaises(models.ModelError):
                    models.execute(request)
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

    def test_measurement_instruction_only_changes_local_general_system(self):
        local = self.request("local")
        system, user, schema = models.prompt_for(local)
        for phrase in ("한 가지 사실이나 한계", "text와 quote에 그대로", "수치, 단위, 지표, 비교 대상, 조건",
                       "질문이나 다른 출처", "claim을 나누세요"):
            self.assertIn(phrase, system)
        for provider in ("google", "anthropic", "codex"):
            other, prompt, spec = models.prompt_for(self.request(provider))
            self.assertNotIn("text와 quote에 그대로", other)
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
        adapter.assert_called_once()
        self.assertEqual(self.generation_events()[0]["reason"], "measurement_mismatch")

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
        # The first claim's quote is not in its source: it is left out and its section heading moves to the
        # section's next claim. A quote that only drops markdown and a line break is the same passage.
        claims = (("**방법**\n첨째", "G1", "PRIVATE_INVENTED_QUOTE"), ("둘째", "G1", "Gap: First fact. Second fact."),
                  ("**한계**\n셋째", "G1", "Third fact."), ("넷째", "G1", "Fourth fact."))
        for provider, adapter in (("google", "_google"), ("local", "_local")):
            with self.subTest(provider=provider):
                request, reply = self.general(provider, *claims)
                with patch.object(models, adapter, return_value=reply):
                    result = models.execute(request)
                self.assertEqual([claim["text"] for claim in result["data"]["claims"]],
                                 ["**방법**\n둘째", "**한계**\n셋째", "넷째"])
                self.assertEqual(result["unverified_claims"], 1)
                self.assertNotIn("unverified_claims", result.get("generation", {}))
                self.assertEqual(self.generation_events(), [])
        # A section whose only claim is left out loses its heading with it.
        request, reply = self.general("google", ("**방법**\n첨째", "G1", "Invented."), ("**한계**\n둘째", "G1", "Third fact."),
                                      ("셋째", "G1", "First fact."), ("넷째", "G1", "Fourth fact."))
        with patch.object(models, "_google", return_value=reply):
            result = models.execute(request)
        self.assertEqual([claim["text"] for claim in result["data"]["claims"]], ["**한계**\n둘째", "셋째", "넷째"])
        # A source number the model wrote into its text, or an oversized claim, is left out the same way.
        for text in ("첨째 [G2]", "첨째" + "가" * models.MAX_CLAIM_CHARS):
            request, reply = self.general("google", (text, "G1", "First fact."), ("둘째", "G1", "Second fact."),
                                          ("셋째", "G1", "Third fact."), ("넷째", "G1", "Fourth fact."))
            with patch.object(models, "_google", return_value=reply):
                result = models.execute(request)
            self.assertEqual(([c["text"] for c in result["data"]["claims"]], result["unverified_claims"]),
                             (["둘째", "셋째", "넷째"], 1))

    def test_a_general_answer_with_too_many_unverifiable_claims_is_not_shown(self):
        cases = (
            ((("첨째", "G1", "First fact."), ("둘째", "G1", "PRIVATE_INVENTED_QUOTE"), ("셋째", "G1", "Third fact.")),
             "quote_not_found"),
            ((("첨째", "G9", "First fact."), ("둘째", "G8", "Second fact."), ("셋째", "G1", "PRIVATE_INVENTED_QUOTE")),
             "unknown_source"),
            ((("PRIVATE_TEXT [G1]", "G1", "First fact."), ("둘째", "G1", "Second fact.")), "citation_marker"),
        )
        for claims, reason in cases:
            with self.subTest(reason=reason):
                request, reply = self.general("google", *claims)
                with patch.object(models, "_google", return_value=reply), self.assertRaises(models.ModelError) as caught:
                    models.execute(request)
                [event] = self.generation_events()
                self.assertEqual((event["phase"], event["code"], event["reason"]), ("evidence_validation", "evidence_invalid", reason))
                self.assertIn("근거 원문에서 찾을 수 없는 것이 너무 많아", str(caught.exception))
                self.assertIn("사유 " + reason, str(caught.exception))
                self.assertIn(event["run_id"], str(caught.exception))
                self.assertNotIn("PRIVATE_", json.dumps(event) + str(caught.exception))
                self.generation_error_log.unlink()

    def test_execute_distinguishes_timeout_internal_and_unverified_provider_errors(self):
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
        import lib.credentials
        result = models.Future()
        with patch.object(models.importlib.util, "find_spec", return_value=object()), \
                patch.object(lib.credentials, "credential_status", return_value={"configured": True}):
            models._check_provider("google", "Gemini", result)
        self.assertTrue(result.result()["available"])
        self.assertNotIn("cost", result.result())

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
                                                "estimated_cost_usd": 0.08292, "cost_basis": "usage"})
        self.assertEqual(result["data"]["claims"], self.reply()["claims"])
        self.assertIsNone(req["settings"]["max_output_tokens"])

    def test_google_usage_above_two_dollars_does_not_block_generation(self):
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
        self.assertEqual(result["generation"]["estimated_cost_usd"], 3.045)
        self.assertEqual(result["generation"]["cost_basis"], "usage")
        self.assertEqual(result["generation"]["calls"], 1)

    def test_missing_provider_usage_returns_an_explicit_upper_estimate(self):
        with patch.object(models, "_google", return_value=self.reply()):
            result = models.execute(self.request("google"))
        self.assertGreater(result["generation"]["estimated_cost_usd"], 0)
        self.assertEqual(result["generation"]["cost_basis"], "upper_estimate")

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

    def test_upper_estimate_above_two_dollars_does_not_block_generation(self):
        req = self.request("google")
        req["params"]["question"] = "x" * 800_000
        with patch.object(models, "_google", return_value=self.reply()) as generate:
            result = models.execute(req)
        self.assertGreater(result["generation"]["estimated_cost_usd"], 2.0)
        self.assertEqual(result["generation"]["cost_basis"], "upper_estimate")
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
