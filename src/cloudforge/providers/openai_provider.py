"""OpenAI adapter using the official SDK and the Responses API (stateless, store=False)."""

from __future__ import annotations

import re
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
from cloudforge.providers.images import model_supports_vision, user_parts

# User-editable via ~/.cloudforge/models.json is planned; this is only a fallback list and may be outdated.
CURATED_OPENAI_MODELS = ["gpt-5", "gpt-5-mini", "gpt-4.1", "gpt-4.1-mini", "gpt-4o", "gpt-4o-mini"]

_REASONING = re.compile(r"^(o\d|gpt-5)")
_CHAT_FILTER = re.compile(r"^(gpt-|o\d|chatgpt-)")
_NON_TEXT = re.compile(r"(embedding|whisper|tts|dall-e|audio|realtime|image|moderation|transcribe|search)")


def _get(obj: Any, name: str, default: Any = None) -> Any:
    if isinstance(obj, dict):
        return obj.get(name, default)
    return getattr(obj, name, default)


def to_responses_input(messages: list[dict[str, Any]]) -> tuple[str | None, list[dict[str, Any]]]:
    """Convert neutral messages to (instructions, Responses API input items)."""
    instructions: str | None = None
    items: list[dict[str, Any]] = []
    for idx, m in enumerate(messages):
        role = m["role"]
        if role == "system":
            instructions = (instructions + "\n\n" if instructions else "") + m["content"]
        elif role == "user":
            text, imgs, _ = user_parts(messages, idx)
            if imgs:
                content = [{"type": "input_text", "text": text}] + [
                    {"type": "input_image", "image_url": f"data:{mime};base64,{b64}"} for mime, b64 in imgs]
                items.append({"role": "user", "content": content})
            else:
                items.append({"role": "user", "content": text})
        elif role == "assistant":
            if m.get("content"):
                items.append({"role": "assistant", "content": m["content"]})
            for tc in m.get("tool_calls", []):
                items.append(
                    {"type": "function_call", "call_id": tc["id"], "name": tc["name"], "arguments": tc["arguments"]}
                )
        elif role == "tool":
            items.append({"type": "function_call_output", "call_id": m["tool_call_id"], "output": m["content"]})
    return instructions, items


class OpenAIProvider(ModelProvider):
    name = "openai"

    def __init__(self, api_key: str | None, base_url: str | None = None, client: Any = None):
        self._api_key = api_key
        self._base_url = base_url
        self._client = client

    @property
    def client(self) -> Any:
        if self._client is None:
            from openai import OpenAI

            kwargs: dict[str, Any] = {"api_key": self._api_key}
            if self._base_url:
                kwargs["base_url"] = self._base_url
            self._client = OpenAI(**kwargs)
        return self._client

    def capabilities(self, model: str) -> Capabilities:
        reasoning = bool(_REASONING.match(model))
        return Capabilities(
            tool_calling=True,
            parallel_tool_calls=True,
            temperature=not reasoning,
            reasoning_effort=reasoning,
            verbosity=model.startswith("gpt-5"),
            streaming=True,
            structured_outputs=True,
            vision=model_supports_vision(model),
            note="Capabilities are inferred from the model name (heuristic); unsupported params are retried without.",
        )

    def curated_models(self) -> list[ModelInfo]:
        return [ModelInfo(m, "curated") for m in CURATED_OPENAI_MODELS]

    def list_models(self) -> list[ModelInfo]:
        try:
            data = self.client.models.list()
            ids = sorted({_get(m, "id") for m in getattr(data, "data", data)})
        except Exception as exc:
            raise self._wrap(exc) from exc
        return [ModelInfo(i, "discovered") for i in ids if _CHAT_FILTER.match(i) and not _NON_TEXT.search(i)]

    def embed(self, texts: list[str], model: str) -> list[list[float]]:
        try:
            resp = self.client.embeddings.create(model=model, input=texts)
        except Exception as exc:
            raise self._wrap(exc) from exc
        return [list(_get(d, "embedding")) for d in resp.data]

    @staticmethod
    def _wrap(exc: Exception) -> ProviderError:
        status = getattr(exc, "status_code", None)
        msg = redact(str(exc))
        if status in (401, 403):
            return ProviderError(f"Authentication failed ({status}). Check your API key. {msg}", "auth")
        if status == 404:
            return ProviderError(f"Model or resource not found. {msg}", "model_not_found")
        if status == 429:
            return ProviderError(f"Rate limited or quota exceeded. {msg}", "rate_limit", retryable=True)
        if status == 400:
            return ProviderError(f"Bad request: {msg}", "bad_request")
        if status is None and type(exc).__name__ in ("APIConnectionError", "APITimeoutError"):
            root, seen = exc, 0
            while root.__cause__ is not None and seen < 5:
                root, seen = root.__cause__, seen + 1
            detail = redact(f"{type(root).__name__}: {root}")[:200]
            hint = ("Cannot reach the API host. Check: internet/VPN (some VPNs block api.openai.com), corporate proxy "
                    "(set HTTPS_PROXY), TLS inspection (set SSL_CERT_FILE to your company CA bundle), firewall. "
                    "Test:  curl -I https://api.openai.com/v1/models")
            return ProviderError(f"{type(exc).__name__}: {msg} [{detail}] {hint}", "network", retryable=True)
        return ProviderError(f"{type(exc).__name__}: {msg}", "api_error", retryable=bool(status and status >= 500))

    def generate(
        self,
        messages: list[dict[str, Any]],
        tools: list[ToolSpec],
        model: str,
        params: dict[str, Any] | None = None,
        on_text: Callable[[str], None] | None = None,
    ) -> ModelResponse:
        params = {k: v for k, v in (params or {}).items() if v is not None}
        caps = self.capabilities(model)
        warnings: list[str] = []
        instructions, items = to_responses_input(messages)
        kwargs: dict[str, Any] = {"model": model, "input": items, "store": False}
        if instructions:
            kwargs["instructions"] = instructions
        if tools:
            kwargs["tools"] = [
                {"type": "function", "name": t.name, "description": t.description, "parameters": t.parameters, "strict": False}
                for t in tools
            ]
        optional: dict[str, Any] = {}
        if "temperature" in params:
            if caps.temperature:
                optional["temperature"] = params["temperature"]
            else:
                warnings.append(f"'temperature' not supported by {model}; ignored.")
        if "reasoning_effort" in params:
            if caps.reasoning_effort:
                optional["reasoning"] = {"effort": params["reasoning_effort"]}
            else:
                warnings.append(f"'reasoning_effort' not supported by {model}; ignored.")
        if "verbosity" in params:
            if caps.verbosity:
                optional["text"] = {"verbosity": params["verbosity"]}
            else:
                warnings.append(f"'verbosity' not supported by {model}; ignored.")
        try:
            try:
                resp = self._create(kwargs, optional, on_text)
            except Exception as exc:
                if optional and getattr(exc, "status_code", None) == 400 and "unsupported" in str(exc).lower():
                    warnings.append(f"Model rejected optional parameters {sorted(optional)}; retried without them.")
                    resp = self._create(kwargs, {}, on_text)
                else:
                    raise
        except ProviderError:
            raise
        except Exception as exc:
            raise self._wrap(exc) from exc
        out = self._parse(resp)
        out.warnings = warnings
        return out

    def _create(self, kwargs: dict[str, Any], optional: dict[str, Any], on_text: Callable[[str], None] | None) -> Any:
        """One Responses API call. With ``on_text`` the reply is streamed; the final response object is returned either way."""
        if on_text is None:
            return self.client.responses.create(**kwargs, **optional)
        final = None
        for ev in self.client.responses.create(**kwargs, **optional, stream=True):
            kind = _get(ev, "type")
            if kind == "response.output_text.delta":
                on_text(_get(ev, "delta", "") or "")
            elif kind in ("response.completed", "response.incomplete"):
                final = _get(ev, "response")
            elif kind in ("response.failed", "error"):
                err = _get(_get(ev, "response"), "error") or _get(ev, "message") or "stream failed"
                raise ProviderError(redact(f"Streaming failed: {_get(err, 'message', err)}"), "api_error")
        if final is None:
            raise ProviderError("The stream ended without a completed response.", "api_error", retryable=True)
        return final

    @staticmethod
    def _parse(resp: Any) -> ModelResponse:
        text_parts: list[str] = []
        calls: list[ToolCall] = []
        for item in _get(resp, "output", []) or []:
            kind = _get(item, "type")
            if kind == "message":
                for part in _get(item, "content", []) or []:
                    if _get(part, "type") == "output_text":
                        text_parts.append(_get(part, "text", ""))
            elif kind == "function_call":
                calls.append(
                    ToolCall(
                        id=_get(item, "call_id") or _get(item, "id"),
                        name=_get(item, "name", ""),
                        raw_arguments=_get(item, "arguments", "{}") or "{}",
                    )
                )
        usage = Usage()
        u = _get(resp, "usage")
        if u is not None:
            details = _get(u, "input_tokens_details")
            usage = Usage(
                input_tokens=_get(u, "input_tokens", 0) or 0,
                output_tokens=_get(u, "output_tokens", 0) or 0,
                total_tokens=_get(u, "total_tokens", 0) or 0,
                cached_tokens=(_get(details, "cached_tokens", 0) or 0) if details is not None else 0,
                reported=True,
            )
        text = "".join(text_parts) or (_get(resp, "output_text", "") or "")
        return ModelResponse(text=text, tool_calls=calls, usage=usage)
