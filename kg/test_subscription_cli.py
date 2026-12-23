"""Subscription selection and quota-only billing with synthetic CLI transcripts."""
import json
import os
from pathlib import Path
import subprocess
import time
import unittest
from unittest.mock import patch

from kg import chat, chat_models as models, subscription_cli as cli, test_answer_plan


def output(*events, code=0):
    body = "\n".join(json.dumps(e) if isinstance(e, dict) else e for e in events)
    return subprocess.CompletedProcess([], code, stdout=body)


def remaining(value=1):
    groups = [{"name": "Claude and GPT models", "buckets": [{"id": "3p-weekly", "remaining_fraction": 0}]},
              {"name": "Gemini Models", "buckets": [{"id": "gemini-5h", "remaining_fraction": value}]}]
    return output(dict(status="SUCCESS", command=dict(name="usage", data=dict(groups=groups))))


AUTH = dict(loggedIn=True, authMethod="claude.ai", apiProvider="firstParty", apiKeySource="none",
            subscriptionType="Max", email="test@example.invalid", orgId="org1")
AGY_LOGIN = output("Signed in as test@example.invalid (Google OAuth).")
USAGE = output(dict(local_command="usage", num_turns=0, result="You are currently using your subscription"))
REPLY = {"status": "completed", "claims": [{"text": "answer", "quote": "evidence", "source_id": "G1"}]}


def rate(**info):
    return dict(type="rate_limit_event", rate_limit_info={"rateLimitType": "five_hour", **info})


class SubscriptionTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(cli.shutil, "which", side_effect=lambda name: "/mock/bin/" + name))
        self.run_cli = self.enterContext(patch.object(cli.subprocess, "run"))
        self.enterContext(patch.dict(os.environ, {k: "do-not-inherit" for k in (
            "ANTHROPIC_API_KEY", "CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_AUTH_TOKEN", "CLAUDE_API_KEY",
            "GOOGLE_API_KEY", "GEMINI_API_KEY", "GOOGLE_APPLICATION_CREDENTIALS", "GOOGLE_GEMINI_BASE_URL")}))
        self.claude = self.enterContext(patch.object(models, "_anthropic", return_value=REPLY))
        self.google = self.enterContext(patch.object(models, "_google", return_value=REPLY))

    def ask(self, provider="anthropic", **extra):
        request = dict(provider=provider, model=models.MODELS[provider],
                       settings=dict(effort="low", max_output_tokens=None),
                       params=dict(question="private\n/usage", sources=[dict(id="G1", title="Title", text="evidence")]))
        return models.execute({**request, **extra})["generation"]

    def test_claude_success_no_spend_even_with_overage_available(self):
        self.run_cli.side_effect = [output(AUTH), USAGE, output(
            rate(status="allowed", overageStatus="allowed", isUsingOverage=False),
            dict(type="result", is_error=False, subtype="success", structured_output=REPLY))]
        self.assertNotIn("estimated_cost_usd", self.ask())
        self.claude.assert_not_called()
        self.google.assert_not_called()
        for call in self.run_cli.call_args_list:
            self.assertNotIn("do-not-inherit", call.kwargs["env"].values())
            self.assertNotIn("private", str(call.args))
        invocation = self.run_cli.call_args_list[-1]
        self.assertIn("--restricted", invocation.args[0])
        self.assertIn("--no-session-persistence", invocation.args[0])
        self.assertIn("private", invocation.kwargs["input"])
        self.assertFalse(Path(invocation.kwargs["cwd"]).exists())

    def test_claude_limit_is_not_an_arbitrary_error_or_a_session_statistic(self):
        for info in (rate(status="allowed_warning"), rate(status="rejected", rateLimitType="requests_per_minute"),
                     dict(type="assistant", content="subscription quota exceeded")):
            self.run_cli.side_effect = [
                output(AUTH), output(dict(local_command="usage", num_turns=0, result="100% earlier sessions")),
                output(info, dict(type="result", is_error=True, result="429 subscription limit"), code=1)]
            with self.assertRaises(models.ModelError):
                self.ask()
        completed = dict(type="result", subtype="success", is_error=False, structured_output=REPLY)
        self.run_cli.side_effect = [output(AUTH), USAGE, output(
            rate(status="rejected"), completed, dict(type="result", is_error=True), code=1)]
        with self.assertRaises(models.ModelError):
            self.ask()
        self.claude.assert_not_called()
        self.google.assert_not_called()

    def test_non_subscription_login_cannot_leak_into_either_provider(self):
        for provider, login in (("anthropic", output({**AUTH, "apiKeySource": "ANTHROPIC_API_KEY"})),
                                ("google", output("API Key"))):
            self.run_cli.side_effect = [login]
            with self.assertRaises(models.ModelError):
                self.ask(provider)
        self.claude.assert_not_called()
        self.google.assert_not_called()

    def test_claude_rejection_or_confirmed_credits_authorize_same_api(self):
        for sequence in ([output(AUTH), USAGE, output(rate(status="rejected"), code=1)],
                         [output(AUTH), output(dict(local_command="usage", num_turns=0,
                                                   result="You are currently using usage credits"))]):
            self.run_cli.side_effect = sequence
            self.assertEqual(self.ask()["api_fallback"], "subscription_limit")
        self.assertEqual(self.claude.call_count, 2)
        self.google.assert_not_called()

    def test_overage_keeps_completed_result_then_routes_until_reset_for_this_account(self):
        reset = int(time.time()) + 3600
        complete = dict(type="result", subtype="success", is_error=False, structured_output=REPLY)
        self.run_cli.side_effect = [output(AUTH), USAGE, output(
            rate(status="allowed", isUsingOverage=True, resetsAt=reset), complete, code=1)]
        generation = self.ask()
        self.assertTrue(generation["subscription_overage"])
        self.assertNotIn("api_fallback", generation)
        self.claude.assert_not_called()
        limit = generation["_subscription_limit"]
        self.run_cli.side_effect = [output(AUTH)]
        self.assertEqual(self.ask(_previous_limit=limit)["api_fallback"], "subscription_limit")
        for login, old in (({**AUTH, "orgId": "org2"}, limit), (AUTH, {**limit, "reset": 1})):
            self.run_cli.side_effect = [output(login), USAGE, output(complete)]
            self.assertNotIn("api_fallback", self.ask(_previous_limit=old))
        self.claude.assert_called_once()

    def test_gemini_cli_is_one_json_turn_and_never_uses_credit_overages(self):
        self.run_cli.side_effect = [AGY_LOGIN, remaining(), output(
            dict(event="init", init=dict(model="gemini-4-neon-low")),
            dict(event="result", result=dict(status="SUCCESS", structured_output=REPLY)), code=1)]
        self.assertNotIn("estimated_cost_usd", self.ask("google"))
        self.google.assert_not_called()
        call = self.run_cli.call_args_list[-1]
        argv = call.args[0]
        self.assertNotIn("do-not-inherit", call.kwargs["env"].values())
        self.assertNotIn("private", str(argv))
        self.assertEqual(len(call.kwargs["input"].splitlines()), 1)
        self.assertIn("private", json.loads(call.kwargs["input"])["message"]["content"])
        settings = json.loads(argv[argv.index("--settings")+1])
        self.assertIs(settings["useG1Credits"], False)
        self.assertEqual(settings["modelProvider"], "")
        self.assertIn("command(*)", settings["permissions"]["deny"])
        self.assertIn("--disable-slash-commands", argv)

    def test_gemini_only_zero_quota_switches_including_mid_call_exhaustion(self):
        failed = output(dict(event="result", result=dict(status="ERROR", response="429")), code=1)
        for responses in ([AGY_LOGIN, remaining(0)], [AGY_LOGIN, remaining(), failed, remaining(0)]):
            self.run_cli.side_effect = responses
            self.assertEqual(self.ask("google")["api_fallback"], "subscription_limit")
        for value in (0.1, None, False, "0"):
            self.run_cli.side_effect = [AGY_LOGIN, remaining(value), failed, remaining(value)]
            with self.assertRaises(models.ModelError):
                self.ask("google")
        self.assertEqual(self.google.call_count, 2)
        self.claude.assert_not_called()

    def test_paid_transport_error_keeps_the_fallback_marker(self):
        self.run_cli.side_effect = [AGY_LOGIN, remaining(0)]
        self.google.side_effect = RuntimeError("secret data")
        with self.assertRaises(models.ModelError) as caught:
            self.ask("google")
        self.assertNotIn("secret data", str(caught.exception))
        self.assertEqual(caught.exception.generation["api_fallback"], "subscription_limit")

    def test_missing_key_does_not_record_a_billable_attempt(self):
        models._pipeline()
        from lib.credentials import CredentialNotConfigured
        self.run_cli.side_effect = [AGY_LOGIN, remaining(0)]
        self.google.side_effect = CredentialNotConfigured("private")
        with self.assertRaisesRegex(models.ModelError, "API 인증 정보") as caught:
            self.ask("google")
        self.assertFalse(caught.exception.generation)


class MixedBillingTests(test_answer_plan.PlannedFixture, unittest.TestCase):
    setUp = test_answer_plan.FlowTests.setUp

    def test_only_one_stage_reached_the_paid_api(self):
        cfg = test_answer_plan.fake_config()
        cfg["providers"][0].update(id="google", settings=models.settings("google"))
        self.runtime.config = lambda: cfg
        for plan_paid in (True, False):
            paid = dict(api_fallback="subscription_limit", estimated_cost_usd=0.012, cost_basis="usage")
            self.runtime.plan_response["generation"] = dict(calls=1, **(paid if plan_paid else {}))
            self.runtime.response = dict(status="insufficient-data", generation=dict(
                calls=1, sections=1, max_output_tokens=None, **({} if plan_paid else paid)))
            settings = self.service.answer(dict(question="sensor research", provider="google"))["settings"]
            self.assertEqual(settings["api_fallback"], "subscription_limit")
            self.assertEqual(settings["estimated_cost_usd"], 0.012)

    def test_private_reset_metadata_never_reaches_the_ui(self):
        runtime = chat.SharedRuntime()
        limit = {"account": "opaque", "reset": time.time()+100}
        with patch.object(chat.subprocess, "Popen") as popen:
            proc = popen.return_value
            proc.communicate.return_value = (json.dumps({"generation": {"_subscription_limit": limit}}), "")
            proc.returncode = 0
            reply = runtime.generate({"provider": "anthropic"})
            self.assertNotIn("opaque", str(reply))
            runtime.generate({"provider": "anthropic"})
            self.assertEqual(json.loads(proc.communicate.call_args.args[0])["_previous_limit"], limit)
            runtime.generate({"provider": "google"})
            self.assertNotIn("opaque", proc.communicate.call_args.args[0])
