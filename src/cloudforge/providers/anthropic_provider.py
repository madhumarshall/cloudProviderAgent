"""Anthropic (Claude) adapter using the Messages API over stdlib HTTP (no extra dependency)."""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from collections.abc import Callable
from typing import Any

from cloudforge.logging.redaction import redact
from cloudforge.providers.base import (
    Capabilities,
    ModelInfo,
    ModelProvider,
    ModelResponse,
    ProviderError,
    ToolCall,
    ToolSpec,
    Usage,
)
from cloudforge.providers.images import user_parts

API_URL = "https://api.anthropic.com/v1"
API_VERSION = "2023-06-01"
DEFAULT_MAX_TOKENS = 4096
CURATED_ANTHROPIC_MODELS = ["claude-sonnet-4-5", "claude-opus-4-1", "claude-haiku-4-5"]  # fallback only; may be outdated

Transport = Callable[[str, str, dict[str, str], dict[str, Any] | None], dict[str, Any]]


def _http(method: str, url: str, headers: dict[str, str], body: dict[str, Any] | None) -> dict[str, Any]:
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=120) as r:  # noqa: S310 (fixed https endpoint)
            return json.loads(r.read().decode())
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode(errors="replace")[:500]
        raise _error(exc.code, detail) from exc
    except (urllib.error.URLError, TimeoutError) as exc:
        raise ProviderError(f"Network error: {redact(str(exc))}", "api_error", retryable=True) from exc


def _error(status: int, detail: str) -> ProviderError:
    msg = redact(detail)
    if status in (401, 403):
        return ProviderError(f"Authentication failed ({status}). Check your API key. {msg}", "auth")
    if status == 404:
        return ProviderError(f"Model or resource not found. {msg}", "model_not_found")
    if status == 429:
        return ProviderError(f"Rate limited or quota exceeded. {msg}", "rate_limit", retryable=True)
    if status == 400:
        return ProviderError(f"Bad request: {msg}", "bad_request")
    return ProviderError(f"HTTP {status}: {msg}", "api_error", retryable=status >= 500)


def to_anthropic_messages(messages: list[dict[str, Any]]) -> tuple[str | None, list[dict[str, Any]]]:
    system: str | None = None
    out: list[dict[str, Any]] = []
    for idx, m in enumerate(messages):
        role = m["role"]
        if role == "system":
            system = (system + "\n\n" if system else "") + m["content"]
        elif role == "user":
            text, imgs, _ = user_parts(messages, idx)
            if imgs:
                blocks = [{"type": "image", "source": {"type": "base64", "media_type": mime, "data": b64}} for mime, b64 in imgs]
                out.append({"role": "user", "content": [*blocks, {"type": "text", "text": text}]})
            else:
                out.append({"role": "user", "content": text})
        elif role == "assistant":
            blocks: list[dict[str, Any]] = []
            if m.get("content"):
                blocks.append({"type": "text", "text": m["content"]})
            for tc in m.get("tool_calls", []):
                try:
                    args = json.loads(tc["arguments"] or "{}")
                except json.JSONDecodeError:
                    args = {}
                blocks.append({"type": "tool_use", "id": tc["id"], "name": tc["name"], "input": args})
            out.append({"role": "assistant", "content": blocks or [{"type": "text", "text": ""}]})
        elif role == "tool":
            block = {"type": "tool_result", "tool_use_id": m["tool_call_id"], "content": m["content"]}
            if out and out[-1]["role"] == "user" and isinstance(out[-1]["content"], list):
                out[-1]["content"].append(block)  # all results of one turn go in a single user message
            else:
                out.append({"role": "user", "content": [block]})
    return system, out


class AnthropicProvider(ModelProvider):
    name = "anthropic"

    def __init__(self, api_key: str | None, base_url: str | None = None, transport: Transport | None = None):
        self._key = api_key
        self._base = (base_url or API_URL).rstrip("/")
        self._transport = transport or _http

    def _headers(self) -> dict[str, str]:
        return {"x-api-key": self._key or "", "anthropic-version": API_VERSION, "content-type": "application/json"}

    def capabilities(self, model: str) -> Capabilities:
        return Capabilities(
            tool_calling=True, parallel_tool_calls=True, temperature=True, reasoning_effort=False, verbosity=False,
            streaming=False, structured_outputs=False, vision=True,
            note="Messages API; streaming and extended thinking are not implemented.",
        )  # fmt: skip

    def curated_models(self) -> list[ModelInfo]:
        return [ModelInfo(m, "curated") for m in CURATED_ANTHROPIC_MODELS]

    def list_models(self) -> list[ModelInfo]:
        data = self._transport("GET", f"{self._base}/models?limit=1000", self._headers(), None)
        return [ModelInfo(m["id"], "discovered") for m in data.get("data", []) if m.get("id")]

    def generate(self, messages: list[dict[str, Any]], tools: list[ToolSpec], model: str,
                 params: dict[str, Any] | None = None, on_text: Any = None) -> ModelResponse:  # fmt: skip
        # on_text is accepted for interface compatibility; this adapter does not stream (capabilities.streaming is False).
        params = {k: v for k, v in (params or {}).items() if v is not None}
        warnings = [f"'{k}' is not supported by anthropic; ignored." for k in ("reasoning_effort", "verbosity") if k in params]
        system, msgs = to_anthropic_messages(messages)
        body: dict[str, Any] = {"model": model, "max_tokens": int(params.get("max_tokens", DEFAULT_MAX_TOKENS)), "messages": msgs}
        if system:
            # Prompt caching: the system prompt + tool list are identical across iterations of a run, so mark them cacheable.
            body["system"] = [{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}]
        if tools:
            body["tools"] = [{"name": t.name, "description": t.description, "input_schema": t.parameters} for t in tools]
        if "temperature" in params:
            body["temperature"] = params["temperature"]
        resp = self._transport("POST", f"{self._base}/messages", self._headers(), body)
        out = self._parse(resp)
        out.warnings = warnings
        return out

    @staticmethod
    def _parse(resp: dict[str, Any]) -> ModelResponse:
        text: list[str] = []
        calls: list[ToolCall] = []
        for b in resp.get("content", []):
            if b.get("type") == "text":
                text.append(b.get("text", ""))
            elif b.get("type") == "tool_use":
                calls.append(ToolCall(id=b["id"], name=b.get("name", ""), raw_arguments=json.dumps(b.get("input", {}))))
        u = resp.get("usage")
        usage = Usage()
        if u:
            i, o = u.get("input_tokens", 0) or 0, u.get("output_tokens", 0) or 0
            usage = Usage(input_tokens=i, output_tokens=o, total_tokens=i + o,
                          cached_tokens=u.get("cache_read_input_tokens", 0) or 0, reported=True)  # fmt: skip
        return ModelResponse(text="".join(text), tool_calls=calls, usage=usage)
