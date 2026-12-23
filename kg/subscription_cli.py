"""Noninteractive Claude Code and Antigravity logins for KG answers only.

Only the CLI's own quota metadata can authorize the paid transport. Never
interpret model prose, an HTTP status or an arbitrary CLI error as permission.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import time


class CLIError(Exception):
    """Only fixed messages may leave this module."""


class QuotaExhausted(CLIError):
    """The selected subscription has reached a usage window limit."""


_COMMANDS = {"anthropic": "claude", "google": "agy"}
_LABELS = {"anthropic": "Claude Code", "google": "Antigravity CLI"}
_GOOGLE_SETTINGS = json.dumps({
    "modelProvider": "", "useG1Credits": False,
    "agentMode": "", "toolPermission": "strict", "disableSlashCommands": True,
    "permissions": {"deny": [action + "(*)" for action in (
        "command", "unsandboxed", "read_file", "write_file", "read_url", "execute_url", "mcp")]},
})
_CLAUDE_FLAGS = ["--safe-mode", "--restricted", "--setting-sources", "", "--strict-mcp-config",
                 "--settings", json.dumps({"forceLoginMethod": "claudeai", "disableAllHooks": True,
                                           "fallbackModel": []})]
_CLAUDE_WINDOWS = {"five_hour", "seven_day", "seven_day_sonnet"}
_INVALID = "구독 CLI 응답을 확인하지 못했습니다. 유료 API로 전환하지 않았습니다."


def _command(provider):
    name = _COMMANDS[provider]
    # Finder and login services may omit ~/.local/bin from PATH.
    path = shutil.which(name) or next((str(d / name) for d in (
        Path.home() / ".local/bin", Path("/opt/homebrew/bin"), Path("/usr/local/bin"))
        if (d / name).is_file() and os.access(d / name, os.X_OK)), None)
    if not path:
        raise CLIError(f"{_LABELS[provider]} 실행 파일을 찾을 수 없습니다.")
    return [path, *(_CLAUDE_FLAGS if provider == "anthropic" else ["--settings", _GOOGLE_SETTINGS])]


def _run(command, directory, timeout, stdin=""):
    if timeout <= 0:
        raise CLIError("구독 CLI 요청 시간이 초과되었습니다.")
    # The login belongs to the OS user. No API tokens, endpoints, cloud
    # credentials, or environment overrides from the KG server are inherited.
    env = {key: os.environ[key] for key in ("HOME", "USER", "LANG", "LC_ALL", "TMPDIR", "PATH")
           if key in os.environ}
    env.update(NO_COLOR="1", CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1")
    try:
        result = subprocess.run(command, cwd=directory, env=env, input=stdin, text=True,
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                timeout=timeout, check=False)
    except subprocess.TimeoutExpired:
        raise CLIError("구독 CLI 요청 시간이 초과되었습니다. 유료 API로 전환하지 않았습니다.") from None
    except (OSError, UnicodeError):
        raise CLIError("구독 CLI를 실행할 수 없습니다. 설치와 로그인 상태를 확인해 주세요.") from None
    if len(result.stdout) > 8_000_000:
        raise CLIError(_INVALID)
    return result


def _json(text):
    try:
        obj = json.loads(text)
    except (ValueError, TypeError, RecursionError):
        raise CLIError(_INVALID) from None
    if not isinstance(obj, dict):
        raise CLIError(_INVALID)
    return obj


def _login(provider, command, directory):
    if provider == "anthropic":
        result = _run([*command, "auth", "status", "--json"], directory, 7)
        status = _json(result.stdout) if not result.returncode else {}
        if (status.get("loggedIn") is not True or status.get("authMethod") != "claude.ai"
                or status.get("apiProvider") != "firstParty" or status.get("apiKeySource") not in (None, "none")
                or str(status.get("subscriptionType")).lower() not in {"pro", "max", "ultra", "team", "enterprise"}):
            raise CLIError("Claude Code 구독 로그인을 확인할 수 없습니다. claude auth login으로 로그인해 주세요.")
        if status.get("orgId") and status.get("email"):
            identity = json.dumps([status["orgId"], status["email"], status["subscriptionType"]])
            return hashlib.sha256(identity.encode()).hexdigest()
    else:
        result = _run([*command, "login", "--status"], directory, 7)
        if result.returncode or "(Google OAuth)" not in result.stdout:
            raise CLIError("Antigravity CLI의 Google 계정 연결을 확인할 수 없습니다. agy login으로 로그인해 주세요.")


def probe(provider):
    with tempfile.TemporaryDirectory(prefix="kg-login-") as directory:
        _login(provider, _command(provider), directory)


def _gemini_quota(command, directory, timeout):
    result = _run([*command, "usage", "--json"], directory, min(12, timeout))
    if result.returncode:
        raise CLIError("Gemini 구독 사용량을 확인할 수 없습니다. 유료 API로 전환하지 않았습니다.")
    obj = _json(result.stdout)
    info = obj.get("command") or {}
    if obj.get("status") != "SUCCESS" or info.get("name") != "usage":
        raise CLIError(_INVALID)
    groups = info.get("data", {}).get("groups", [])
    for group in groups:
        if group.get("name") != "Gemini Models":
            continue
        for bucket in group.get("buckets", []):
            remaining = bucket.get("remaining_fraction")
            if (bucket.get("id") in {"gemini-weekly", "gemini-5h"}
                    and type(remaining) in (float, int) and remaining == 0):
                raise QuotaExhausted("Gemini 구독 한도 소진")


def _structured(result, field):
    answer = result.get("structured_output")
    if answer is None:
        answer = _json(result.get(field))
    if not isinstance(answer, dict) or len(json.dumps(answer, ensure_ascii=False)) > 1_000_000:
        raise CLIError(_INVALID)
    return answer


def _gemini(command, directory, deadline, model, effort, schema, prompt):
    _gemini_quota(command, directory, deadline - time.monotonic())
    # One JSON line protects literal newlines in both user text and attachments.
    message = json.dumps({"event": "user", "message": {"content": prompt}}, ensure_ascii=False)
    remaining = deadline - time.monotonic()
    run = _run([*command, "--sandbox", "--disable-slash-commands", "--model", f"{model}-{effort}",
                "--input-format", "stream-json", "--output-format", "stream-json",
                "--json-schema", schema, "--print-timeout", f"{max(1, int(remaining))}s"],
               directory, remaining, message + "\n")
    results = []
    for line in run.stdout.splitlines():
        event = _json(line)
        if event.get("event") == "init" and event.get("init", {}).get("model") != f"{model}-{effort}":
            raise CLIError("Antigravity CLI 응답 모델과 선택한 모델이 일치하지 않습니다.")
        if event.get("event") == "result":
            results.append(event.get("result") or {})
    if len(results) > 1:
        raise CLIError(_INVALID)
    # A complete schema response takes precedence over a later CLI shutdown
    # error. Never repeat an already-answered question on the paid API.
    if not results or results[0].get("status") != "SUCCESS":
        # The last available quota may have been spent by another concurrent
        # section. A generic RESOURCE_EXHAUSTED or 429 alone is not proof.
        _gemini_quota(command, directory, deadline - time.monotonic())
        raise CLIError("Antigravity CLI 요청에 실패했습니다. Gemini 모델과 연결 상태를 확인해 주세요.")
    return _structured(results[0], "response")


def _claude(command, directory, deadline, model, effort, schema, prompt, request, account):
    flags = ["--tools", "", "--permission-mode", "dontAsk", "--permission-prompts", "none", "--no-session-persistence",
             "--no-chrome", "--model", model, "--effort", effort, "-p"]
    previous = request.get("_previous_limit") or {}
    if account and previous.get("account") == account and previous.get("reset", 0) > time.time():
        raise QuotaExhausted("Claude 구독 한도 소진")
    # /usage is a local CLI command. Inspect the billing header only, never
    # percentages from the unrelated historical session statistics below it.
    usage = _run([*command, *flags, "--output-format", "json", "/usage"],
                 directory, min(12, deadline - time.monotonic()))
    if usage.returncode == 0:
        local = _json(usage.stdout)
        if (local.get("local_command") == "usage" and local.get("num_turns") == 0
                and re.match(r"^You are currently using (?:your )?(?:extra usage|usage credits|overage)\b",
                             local.get("result", ""), re.I)):
            raise QuotaExhausted("Claude 구독 한도 소진")
    run = _run([*command, *flags, "--disable-slash-commands", "--output-format", "stream-json",
                "--verbose", "--json-schema", schema], directory, deadline - time.monotonic(), prompt)
    result = None
    limited = False
    for line in run.stdout.splitlines():
        event = _json(line)
        if event.get("type") == "rate_limit_event":
            info = event.get("rate_limit_info") or {}
            if info.get("rateLimitType") in _CLAUDE_WINDOWS:
                overage = info.get("isUsingOverage") is True
                exhausted = overage or info.get("status") == "rejected"
                reset = info.get("resetsAt")
                if exhausted and account and type(reset) in (int, float) and time.time() < reset < time.time()+8*86400:
                    request["_next_limit"] = {"account": account, "reset": reset}
                limited |= exhausted
                if overage:
                    # A successful response may already have consumed account
                    # credits. Keep it; do not pay a second time for this answer.
                    request["_overage"] = True
        elif event.get("type") == "result":
            if result is not None:
                raise CLIError(_INVALID)
            result = event
    if not result or result.get("is_error") is not False or result.get("subtype") != "success":
        if limited:
            raise QuotaExhausted("Claude 구독 한도 소진")
        raise CLIError("Claude Code 요청에 실패했습니다. 구독 로그인과 모델 상태를 확인해 주세요.")
    if result.get("modelUsage") and set(result["modelUsage"]) != {model}:
        raise CLIError("Claude Code 응답 모델과 선택한 모델이 일치하지 않습니다.")
    return _structured(result, "result")


def generate(provider, request, system, user, schema):
    deadline = time.monotonic() + request.get("timeout", 570)
    model, effort = request["model"], request["settings"]["effort"]
    if not re.fullmatch(r"[a-z0-9][a-z0-9.-]+", model) or effort not in {"low", "medium", "high", "xhigh", "max"}:
        raise CLIError("구독 모델 설정이 잘못되었습니다.")
    command = _command(provider)
    prompt = system + "\n\n" + user
    encoded = json.dumps(schema, ensure_ascii=False, separators=(",", ":"))
    with tempfile.TemporaryDirectory(prefix="kg-subscription-") as directory:
        account = _login(provider, command, directory)
        if provider == "anthropic":
            return _claude(command, directory, deadline, model, effort, encoded, prompt, request, account)
        return _gemini(command, directory, deadline, model, effort, encoded, prompt)
