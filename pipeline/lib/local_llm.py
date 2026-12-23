"""Local answer model for offline Deep Research: Qwen3.8-Flash-Next served by oMLX.

oMLX exposes an OpenAI-compatible API on loopback and requires a bearer key.
The key stays in this process (env ``OMLX_API_KEY`` or the ``omlx-local``
keychain item that the ``flashnext`` CLI also reads); the browser talks only to
``serve_local``'s same-origin ``/api/local-llm`` route.
"""
from __future__ import annotations

import getpass
import json
import os
from urllib.parse import urlparse
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener

from lib.credentials import os_keyring_secret

LOCAL_LLM_MODEL = "Qwen3.8-Flash-Next-oQ4e-mtp"
KEYCHAIN_SERVICE = "omlx-local"

# Proxies must never see loopback traffic (the flashnext CLI does the same).
_OPENER = build_opener(ProxyHandler({}))


class LocalLLMError(RuntimeError):
    """oMLX is unreachable, unauthenticated, or answered unexpectedly."""


def omlx_url() -> str:
    url = os.environ.get("OMLX_URL", "http://127.0.0.1:8001")
    if urlparse(url).hostname not in {"127.0.0.1", "::1", "localhost"}:
        raise LocalLLMError("oMLX endpoint must be loopback")
    return url.rstrip("/")


_keychain_cache: str = ""


def api_key() -> str:
    """Env key, else the keychain item. A keychain read costs ~2 s on macOS,
    so it is cached for the process; a 401 from oMLX clears the cache."""
    global _keychain_cache
    key = os.environ.get("OMLX_API_KEY", "").strip()
    if key:
        return key
    if not _keychain_cache:
        _keychain_cache = os_keyring_secret(KEYCHAIN_SERVICE, getpass.getuser())
    if not _keychain_cache:
        raise LocalLLMError("OMLX_API_KEY 또는 키체인 omlx-local 항목이 필요합니다")
    return _keychain_cache


def _forget_key_on_401(exc: HTTPError) -> None:
    global _keychain_cache
    if exc.code == 401:
        _keychain_cache = ""


def _request(path: str, body: dict | None = None) -> Request:
    endpoint = omlx_url()  # Reject non-loopback targets before accessing the keychain.
    headers = {"Authorization": "Bearer " + api_key()}
    data = None
    if body is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
    return Request(endpoint + path, data=data, headers=headers, method="POST" if data else "GET")


def model_info(timeout: float = 5) -> dict:
    """``{"model", "context_window"}`` of the configured model as oMLX serves it."""
    try:
        with _OPENER.open(_request("/v1/models"), timeout=timeout) as response:
            listing = json.loads(response.read().decode("utf-8"))
    except HTTPError as exc:
        _forget_key_on_401(exc)
        raise LocalLLMError(f"oMLX 모델 목록 요청 실패: HTTP {exc.code}") from exc
    except OSError as exc:
        raise LocalLLMError(f"oMLX 에 연결할 수 없습니다: {exc}") from exc
    for entry in listing.get("data") or []:
        if entry.get("id") == LOCAL_LLM_MODEL:
            window = entry.get("max_model_len")
            if not isinstance(window, int) or window <= 0:
                raise LocalLLMError("oMLX did not report the model context window")
            return {"model": LOCAL_LLM_MODEL, "context_window": window}
    raise LocalLLMError(f"oMLX 에 {LOCAL_LLM_MODEL} 모델이 없습니다")


def chat_request(system: str, user: str, max_tokens: int, stream: bool,
                 json_schema: dict | None = None, thinking_budget: int = 0) -> Request:
    """Chat completion for the fixed local model.

    ``max_tokens`` sizes the visible answer. A positive ``thinking_budget``
    lets the model reason first: oMLX closes the reasoning after that many
    tokens (it arrives as ``reasoning_content``, apart from ``content``), and
    the cap grows by the budget. Without it thinking is off. Reasoning made
    the local reviews far better (2.50 to 3.93 of 5, eval 2026-12-11) at about
    ten times the latency. ``json_schema`` asks oMLX for strict structured
    output; its grammar suppresses reasoning, so the two are not combined.
    """
    if thinking_budget and json_schema is not None:
        raise ValueError("oMLX's json_schema grammar suppresses thinking")
    body = {
        "model": LOCAL_LLM_MODEL,
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        "max_tokens": max_tokens + thinking_budget,
        "stream": stream,
        "chat_template_kwargs": {"enable_thinking": thinking_budget > 0},
    }
    if thinking_budget:
        body["thinking_budget"] = thinking_budget
    if json_schema is not None:
        body["response_format"] = {"type": "json_schema", "json_schema": {
            "name": "response", "strict": True, "schema": json_schema}}
    return _request("/v1/chat/completions", body)


def open_chat(system: str, user: str, max_tokens: int, stream: bool, timeout: float = 1800,
              json_schema: dict | None = None, thinking_budget: int = 0):
    """Open the oMLX response. HTTP errors propagate as ``urllib.error.HTTPError``."""
    try:
        return _OPENER.open(chat_request(system, user, max_tokens, stream, json_schema, thinking_budget),
                            timeout=timeout)
    except HTTPError as exc:
        _forget_key_on_401(exc)
        raise
