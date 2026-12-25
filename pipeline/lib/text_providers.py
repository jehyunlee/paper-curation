"""Explicit structured-text provider adapters.

This module deliberately has no provider fallback: callers must select a
provider and retry explicitly after an error.
"""
from __future__ import annotations

import hashlib
import json
from copy import deepcopy

from lib.local_llm import LOCAL_LLM_MODEL

DEFAULT_MODELS = {
    "anthropic": "claude-sonnet-5",
    "openai": "gpt-5",
    "google": "gemini-4-neon",
    # Qwen3.8-Flash-Next on this machine's oMLX (lib.local_llm); summary and chat only.
    "local": LOCAL_LLM_MODEL,
}
CLOUD_PROVIDERS = frozenset(("anthropic", "openai", "google"))

# Paper reviews (the review call and its Data Artifacts call) use their own
# model per provider. Anthropic reviews moved to Sonnet 5.5 on 2026-12-10 after
# reports/review-model-eval/20261210-101834: higher quality than Sonnet 5
# (4.47 vs 4.29), 8/8 complete, lower cost and latency. Other Anthropic
# capabilities (related-paper explanations, summary/chat) keep DEFAULT_MODELS.
# Existing review.md files are not regenerated: a change applies to new reviews
# (the review cache key includes the model, so old cache entries simply miss).
SUBSCRIPTION_REF = "credential:claude-subscription"
REVIEW_CAPABILITIES = frozenset(("review", "data_artifacts"))
# A personal Claude plan (Claude Code CLI) answers every structured text task
# with its one supported model, Sonnet 5.5; no API key is read.
SUBSCRIPTION_CAPABILITIES = frozenset(("review", "data_artifacts", "summary", "chat", "comparison"))
SUBSCRIPTION_MODEL = "claude-sonnet-5-5"


def model_for(provider: str, capability: str, credential_ref: str | None = None) -> str:
    """The one model a selection runs on; the subscription has its own."""
    if credential_ref == SUBSCRIPTION_REF and provider == "anthropic":
        return SUBSCRIPTION_MODEL
    return (REVIEW_MODELS if capability in REVIEW_CAPABILITIES else DEFAULT_MODELS)[provider]
REVIEW_MODELS = {
    "anthropic": "claude-sonnet-5-5",
    "openai": DEFAULT_MODELS["openai"],
    "google": DEFAULT_MODELS["google"],
}

# These models answer a forced tool_choice with HTTP 400 ("tool_choice: type
# 'tool' and 'any' are not supported for this model"); they get the schema
# through structured outputs (output_config.format) instead of emit_* tools.
ANTHROPIC_JSON_OUTPUT_MODELS = frozenset(("claude-sonnet-5-5", "claude-opus-5-5"))

# Thinking models count their reasoning against the output cap. Callers size
# max_output_tokens for the visible answer, so these calls get the allowance on
# top; only tokens actually produced are billed. gemini-4-neon spent 4,668
# thinking tokens before a 1,402-token review (a 6,000 cap truncated it), and
# Sonnet 5.5 spent 1,291 of the 2,500-token Data Artifacts cap on adaptive
# thinking, truncating the breast-pathology review 14066 (2026-12-11). Forced
# tool use (the other Anthropic models) does not think. Mirrors the browser's
# REASONING_ALLOWANCE in build_topic_index.py.
REASONING_ALLOWANCE = 16_384


def reasoning_allowance(provider: str, model: str) -> int:
    if provider == "google" or (provider == "anthropic" and model in ANTHROPIC_JSON_OUTPUT_MODELS):
        return REASONING_ALLOWANCE
    return 0


def output_token_bound(provider: str, model: str, max_output_tokens: int) -> int:
    """Billed output-token cap of one call, as sent to the provider."""
    return max_output_tokens + reasoning_allowance(provider, model)


class TextProviderError(RuntimeError):
    """Safe adapter error; messages must not contain credentials."""


class ProviderSelectionError(TextProviderError): pass
class AuthenticationError(TextProviderError): pass
class ProviderResponseError(TextProviderError): pass
class ProviderTruncatedError(ProviderResponseError): pass
class ProviderSchemaError(ProviderResponseError):
    """The response parsed but does not match the requested schema."""
class UnsupportedCapabilityError(TextProviderError): pass


def _safe_error(exc: Exception) -> TextProviderError:
    name = type(exc).__name__.lower()
    if "auth" in name or "permission" in name or "apierror" in name and "401" in str(exc):
        return AuthenticationError("provider authentication failed")
    return ProviderResponseError("provider request failed")


def _validate_selection(provider: str, model: str | None, capability: str,
                        credential_ref: str | None = None) -> str:
    if not isinstance(capability, str) or capability not in {"summary", "chat", "comparison", "review", "data_artifacts"}:
        raise UnsupportedCapabilityError("unsupported text capability")
    if not isinstance(provider, str) or provider not in DEFAULT_MODELS:
        raise ProviderSelectionError("unsupported text provider")
    if capability in REVIEW_CAPABILITIES and provider not in CLOUD_PROVIDERS:
        raise UnsupportedCapabilityError(f"{capability} requires a cloud provider")
    if provider == "local" and capability not in {"summary", "chat"}:
        raise UnsupportedCapabilityError("unsupported local model capability")
    expected = model_for(provider, capability, credential_ref)
    chosen = model or expected
    if chosen != expected:
        raise ProviderSelectionError("unsupported model for provider")
    return chosen


def _credential(provider: str, credential_ref: str | None) -> str:
    if provider == "local":
        return ""
    from lib.credentials import CredentialsError, resolve_credential
    try:
        return resolve_credential(provider, credential_ref)
    except CredentialsError as exc:
        raise AuthenticationError("selected provider credential is unavailable") from exc


def _usage(value) -> dict:
    value = value or {}
    get = value.get if isinstance(value, dict) else lambda key, default=0: getattr(value, key, default)
    output = get("output_tokens", get("completion_tokens", None))
    if output is None:
        # Gemini reports thinking separately; OpenAI completion_tokens already
        # includes its reasoning tokens, so never add them twice.
        output = int(get("candidates_token_count", 0) or 0) + int(get("thoughts_token_count", 0) or 0)
    return {"input_tokens": int(get("input_tokens", get("prompt_tokens", get("prompt_token_count", 0))) or 0),
            "output_tokens": int(output or 0)}


def _parse_json(value) -> dict:
    if isinstance(value, dict):
        return value
    if not isinstance(value, str):
        raise ProviderResponseError("provider returned no structured payload")
    try:
        parsed = json.loads(value)
    except (TypeError, ValueError) as exc:
        raise ProviderResponseError("provider returned malformed structured payload") from exc
    if not isinstance(parsed, dict):
        raise ProviderResponseError("provider returned malformed structured payload")
    return parsed


def _strict_schema(schema: dict) -> dict:
    """Copy a schema and make every object closed for strict OpenAI output."""
    result = deepcopy(schema)
    def close(value):
        if isinstance(value, dict):
            if value.get("type") == "object":
                value["additionalProperties"] = False
            for child in value.values():
                close(child)
        elif isinstance(value, list):
            for child in value:
                close(child)
    close(result)
    return result


def _decode_stringified_containers(data: dict, schema: dict) -> dict:
    """Parse top-level array/object properties that arrived as JSON text.

    Anthropic tool use returned the Data Artifacts array as a JSON-encoded
    string (LabOS 10973), sometimes of the whole object
    (``{"data_artifacts": "{\"data_artifacts\": [...]}"}``); the content was
    complete, only its encoding differed. It also wrapped a whole comparison
    object under one unknown key (``{"parameter name": {"forward": ...}}``);
    such a single wrapper around a value that has every required property is
    removed. Validation still runs on the result.
    """
    properties = schema.get("properties") if isinstance(schema, dict) else None
    if not isinstance(properties, dict):
        return data
    required = set(schema.get("required") or ())
    if (isinstance(data, dict) and len(data) == 1 and required):
        (key, inner), = data.items()
        if key not in properties and isinstance(inner, dict) and required <= set(inner):
            data = inner
    fixed = dict(data)
    for name, spec in properties.items():
        value = fixed.get(name)
        kind = spec.get("type") if isinstance(spec, dict) else None
        if isinstance(value, str) and kind in {"array", "object"}:
            try:
                parsed = json.loads(value)
            except ValueError:
                continue
            expected = list if kind == "array" else dict
            if isinstance(parsed, dict) and isinstance(parsed.get(name), expected) and set(parsed) == {name}:
                parsed = parsed[name]
            if isinstance(parsed, expected):
                fixed[name] = parsed
    return fixed


def _validate_schema_shape(data: dict, schema: dict) -> None:
    try:
        import jsonschema
        jsonschema.validate(data, schema)
    except ImportError as exc:
        raise ProviderResponseError("JSON schema validation is unavailable") from exc
    except Exception as exc:
        raise ProviderSchemaError("provider returned invalid structured payload") from exc


def _call_local(system, prompt, schema, max_output_tokens):
    """Structured output from oMLX on loopback; its key never leaves lib.local_llm."""
    from lib import local_llm
    # The grammar alone does not tell the model what the fields mean: with only
    # the constraint, the earlier local model (Qwen4) answered status=insufficient-data above supported
    # claims. State the same contract in the prompt as well.
    system = (system + "\nReturn ONLY a JSON object matching this JSON Schema:\n"
              + json.dumps(schema, ensure_ascii=False))
    try:
        with local_llm.open_chat(system, prompt, max_output_tokens, stream=False,
                                 timeout=600, json_schema=schema) as response:
            result = json.loads(response.read().decode("utf-8"))
    except local_llm.LocalLLMError as exc:
        raise ProviderSelectionError(str(exc)) from exc
    except Exception as exc:
        raise _safe_error(exc) from exc
    choice = (result.get("choices") or [None])[0]
    if not choice or choice.get("finish_reason") == "length":
        raise ProviderTruncatedError("provider response was truncated")
    return _parse_json((choice.get("message") or {}).get("content")), _usage(result.get("usage"))


def generate_structured(provider, model, system, prompt, schema, *, capability, max_output_tokens, credential_ref=None) -> dict:
    """Call exactly the selected provider and return validated JSON metadata."""
    subscription = credential_ref == SUBSCRIPTION_REF
    if subscription and (provider != "anthropic" or capability not in SUBSCRIPTION_CAPABILITIES):
        raise ProviderSelectionError("Claude subscription supports Anthropic text tasks only")
    chosen = _validate_selection(provider, model, capability, credential_ref)
    if not isinstance(schema, dict) or not isinstance(max_output_tokens, int) or max_output_tokens < 1:
        raise ProviderSelectionError("invalid structured generation request")
    # Review callers may pass the existing Anthropic tool declaration directly.
    # Normalize it without mutating that canonical module-level constant.
    validation_schema = schema.get("input_schema", schema) if capability == "review" else schema
    if not isinstance(validation_schema, dict):
        raise ProviderSelectionError("invalid structured generation request")
    key = None if subscription else _credential(provider, credential_ref)
    provider_schema = _strict_schema(validation_schema)
    tool_name = "emit_review" if capability == "review" else "emit_json"
    tool = {"name": tool_name, "input_schema": provider_schema}
    if capability == "review":
        from run_update_force import REVIEW_TOOL_SCHEMA
        tool["description"] = REVIEW_TOOL_SCHEMA["description"]
    try:
        if subscription:
            from lib import claude_subscription
            data = claude_subscription.generate(chosen, system, prompt, provider_schema)
            usage = {}
        elif provider == "local":
            data, usage = _call_local(system, prompt, provider_schema, max_output_tokens)
        elif provider == "anthropic" and chosen in ANTHROPIC_JSON_OUTPUT_MODELS:
            from anthropic import Anthropic, transform_schema
            # transform_schema moves keywords the grammar rejects (integer
            # minimum/maximum, maxItems) into descriptions; the original schema
            # is still enforced by _validate_schema_shape below.
            # Streamed: the SDK refuses a non-streaming call whose cap could
            # run past 10 minutes, and the reasoning allowance crosses that.
            with Anthropic(api_key=key, max_retries=0).messages.stream(model=chosen,
                    max_tokens=output_token_bound(provider, chosen, max_output_tokens),
                    system=(system + "\n" + tool.get("description", "")).strip(), messages=[{"role": "user", "content": prompt}],
                    output_config={"format": {"type": "json_schema", "schema": transform_schema(provider_schema)}}) as stream:
                response = stream.get_final_message()
            if getattr(response, "stop_reason", None) == "max_tokens": raise ProviderTruncatedError("provider response was truncated")
            text = next((b.text for b in getattr(response, "content", []) if getattr(b, "type", "") == "text"), None)
            data, usage = _parse_json(text), _usage(getattr(response, "usage", None))
        elif provider == "anthropic":
            from anthropic import Anthropic, transform_schema
            # Strict tool use makes the grammar enforce the schema: without it
            # claude-sonnet-5 dropped the required comparison `status` field
            # (2026-12-23). transform_schema as in the JSON-output path above.
            strict_tool = {**tool, "input_schema": transform_schema(provider_schema), "strict": True}
            response = Anthropic(api_key=key, max_retries=0).messages.create(model=chosen, max_tokens=max_output_tokens,
                system=system, messages=[{"role": "user", "content": prompt}],
                tools=[strict_tool], tool_choice={"type": "tool", "name": tool_name})
            if getattr(response, "stop_reason", None) == "max_tokens": raise ProviderTruncatedError("provider response was truncated")
            blocks = getattr(response, "content", [])
            block = next((b for b in blocks if getattr(b, "type", "") == "tool_use" and getattr(b, "name", "") == tool_name), None)
            if block is None: raise ProviderResponseError("provider did not return required tool payload")
            data, usage = _parse_json(getattr(block, "input", None)), _usage(getattr(response, "usage", None))
        elif provider == "openai":
            from openai import OpenAI
            response = OpenAI(api_key=key, max_retries=0).chat.completions.create(model=chosen, max_completion_tokens=max_output_tokens,
                messages=[{"role": "system", "content": system}, {"role": "user", "content": prompt}],
                response_format={"type": "json_schema", "json_schema": {"name": "response", "strict": True, "schema": provider_schema}})
            choice = response.choices[0] if getattr(response, "choices", None) else None
            if choice is None or getattr(choice, "finish_reason", None) == "length": raise ProviderTruncatedError("provider response was truncated")
            data, usage = _parse_json(getattr(getattr(choice, "message", None), "content", None)), _usage(getattr(response, "usage", None))
        else:
            from google import genai
            from google.genai import types
            client = genai.Client(api_key=key, http_options=types.HttpOptions(
                retryOptions=types.HttpRetryOptions(attempts=1)))
            response = client.models.generate_content(model=chosen, contents=prompt,
                config=types.GenerateContentConfig(system_instruction=system, response_mime_type="application/json", response_json_schema=provider_schema, max_output_tokens=output_token_bound(provider, chosen, max_output_tokens)))
            candidates = getattr(response, "candidates", []) or []
            finish_reason = getattr(response, "finish_reason", None)
            if candidates:
                finish_reason = getattr(candidates[0], "finish_reason", finish_reason)
            if str(finish_reason).upper().endswith(("MAX_TOKENS", "LENGTH")): raise ProviderTruncatedError("provider response was truncated")
            data, usage = _parse_json(getattr(response, "text", None)), _usage(getattr(response, "usage_metadata", None))
    except TextProviderError:
        raise
    except Exception as exc:
        raise _safe_error(exc) from exc
    if not data:
        raise ProviderResponseError("provider returned empty structured payload")
    data = _decode_stringified_containers(data, validation_schema)
    if capability == "review":
        data = validate_review_payload(data)
    _validate_schema_shape(data, validation_schema)
    return {"data": data, "provider": provider, "model": chosen, "usage": usage,
            "provenance": {"schema": "text-provider-v1", "schema_sha256": hashlib.sha256(json.dumps(validation_schema, sort_keys=True, separators=(",", ":")).encode()).hexdigest(), "input_sha256": hashlib.sha256((system + "\n" + prompt).encode()).hexdigest()}}


def validate_review_payload(data) -> dict:
    """Apply the existing review completeness contract lazily."""
    from run_update_force import _review_response_is_complete, _salvage_review_data
    fixed = _salvage_review_data(data)
    if not _review_response_is_complete(fixed):
        raise ProviderResponseError("review payload is incomplete")
    return fixed
