"""Simulate the official CLI. No login, generation or real home access."""
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from lib import claude_subscription as cli


MODEL = "claude-sonnet-5-5"
PLAN = dict(loggedIn=True, authMethod="claude.ai", apiProvider="firstParty", subscriptionType="max")
SCHEMA = {"type": "object", "properties": {"summary": {"type": "string"}},
          "required": ["summary"], "additionalProperties": False}
OK = dict(type="result", subtype="success", is_error=False, modelUsage={MODEL: {}},
          structured_output={"summary": "검증 문장"})


def reply(body, code=0):
    return subprocess.CompletedProcess([], code, json.dumps(body))


class ClaudeSubscriptionTests(unittest.TestCase):
    def setUp(self):
        self.binary = self.enterContext(patch.object(cli.shutil, "which", return_value="/test/claude"))
        self.run = self.enterContext(patch.object(cli.subprocess, "run"))

    def test_only_personal_plans_enabled(self):
        for plan in ("Pro", "max", "ultra"):
            self.run.return_value = reply(dict(PLAN, subscriptionType=plan))
            self.assertTrue(cli.available())
            self.assertEqual(self.run.call_args.args[0][-3:], ["auth", "status", "--json"])
        for update in ({"loggedIn": False}, {"loggedIn": "true"}, {"apiProvider": "bedrock"},
                       {"authMethod": "api_key"}, {"apiKeySource": "apiKeyHelper"},
                       {"subscriptionType": "team"}, {"subscriptionType": "enterprise"},
                       {"subscriptionType": None}, {"subscriptionType": "free"}):
            self.run.reset_mock()
            self.run.return_value = reply(dict(PLAN, **update))
            self.assertFalse(cli.available())
            with self.assertRaises(cli.SubscriptionError):
                cli.generate(MODEL, "", "restricted", SCHEMA)
            self.assertEqual(self.run.call_count, 2)
            self.assertTrue(all("-p" not in c.args[0] for c in self.run.call_args_list))

    def test_missing_cli_invalid_status_and_timeout_are_unavailable(self):
        self.binary.return_value = None
        self.assertFalse(cli.available())
        self.run.assert_not_called()
        self.binary.return_value = "/test/claude"
        self.run.side_effect = [reply(PLAN, 1), reply(None), subprocess.CompletedProcess([], 0, "{"),
                                subprocess.TimeoutExpired("private", 1)]
        for _ in range(4):
            self.assertFalse(cli.available())

    def test_authenticated_generation_isolated_and_stdin_only(self):
        private = dict(ANTHROPIC_API_KEY="key", ANTHROPIC_AUTH_TOKEN="token", CLAUDE_CONFIG_DIR="other",
                       ANTHROPIC_BASE_URL="https://example.org", CLAUDE_CODE_USE_BEDROCK="1",
                       CLAUDE_CODE_OAUTH_TOKEN="token", OPENAI_API_KEY="key", NODE_OPTIONS="unsafe")
        self.run.side_effect = [reply(PLAN), reply(OK)]
        prompt = "논문을 분석하고 `emit_review` 도구를 호출해 리뷰 필드를 채워라. private-paper"
        with patch.dict(os.environ, private):
            data = cli.generate(MODEL, "private-instructions", prompt, SCHEMA)
        self.assertEqual(data, OK["structured_output"])
        auth, generation = self.run.call_args_list
        self.assertEqual(auth.kwargs["env"], generation.kwargs["env"])
        self.assertEqual(auth.kwargs["cwd"], generation.kwargs["cwd"])
        self.assertFalse(Path(auth.kwargs["cwd"]).exists())
        for call in (auth, generation):
            args = call.args[0]
            self.assertFalse(set(private).intersection(call.kwargs["env"]))
            self.assertNotIn("private-", str(args))
            self.assertIs(call.kwargs["stderr"], subprocess.DEVNULL)
            self.assertNotIn("--bare", args)
            for flag in ("--safe-mode", "--restricted", "--strict-mcp-config"):
                self.assertIn(flag, args)
            self.assertEqual(args[args.index("--setting-sources") + 1], "")
            settings = json.loads(args[args.index("--settings") + 1])
            self.assertEqual(settings["forceLoginMethod"], "claudeai")
            self.assertEqual(settings["availableModels"], [MODEL])
        args = generation.args[0]
        for flag in ("-p", "--disable-slash-commands", "--no-session-persistence"):
            self.assertIn(flag, args)
        for flag, value in (("--model", MODEL), ("--permission-mode", "dontAsk"),
                            ("--permission-prompts", "none"), ("--tools", ""), ("--output-format", "json")):
            self.assertEqual(args[args.index(flag) + 1], value)
        self.assertEqual(json.loads(args[args.index("--json-schema") + 1]), SCHEMA)
        self.assertIsNone(auth.kwargs["input"])
        content = json.loads(generation.kwargs["input"])
        self.assertEqual(content["instructions"], "private-instructions")
        self.assertIn("private-paper", content["request"])
        self.assertNotIn("emit_review", content["request"])

    def test_failures_do_not_retry_or_expose_paper_output(self):
        with self.assertRaises(cli.SubscriptionError):
            cli.generate("sonnet", "", "secret", SCHEMA)
        self.run.assert_not_called()
        for bad in (reply(OK, 1), reply(dict(OK, is_error=True)), reply(dict(OK, subtype="error_max_turns")),
                    reply(dict(OK, modelUsage={"other": {}})), reply(dict(OK, model="other")),
                    reply(dict(OK, structured_output={"summary": 3, "secret": 42})),
                    reply(dict(OK, structured_output=None, result="secret")),
                    subprocess.TimeoutExpired("secret", 1), OSError("secret")):
            self.run.reset_mock()
            self.run.side_effect = [reply(PLAN), bad]
            with self.assertRaises(cli.SubscriptionError) as error:
                cli.generate(MODEL, "", "secret", SCHEMA)
            self.assertNotIn("secret", str(error.exception))
            self.assertEqual(self.run.call_count, 2)
            self.assertFalse(Path(self.run.call_args.kwargs["cwd"]).exists())
