"""OpenAI-compatible adapter (Chat Completions API) for Kimi/Moonshot, DeepSeek, OpenRouter, Ollama, LM Studio, etc.

Uses the official ``openai`` SDK pointed at another ``base_url``. Capabilities are generic because compatible servers
differ; optional parameters are only sent when explicitly configured and are retried without on a 400.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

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
from cloudforge.providers.openai_provider import OpenAIProvider, _get


def to_chat_messages(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for idx, m in enumerate(messages):
        role = m["role"]
        if role == "assistant":
            msg: dict[str, Any] = {"role": "assistant", "content": m.get("content") or None}
            if m.get("tool_calls"):
                msg["tool_calls"] = [
                    {"id": tc["id"], "type": "function", "function": {"name": tc["name"], "arguments": tc["arguments"]}}
                    for tc in m["tool_calls"]
                ]
            out.append(msg)
        elif role == "tool":
            out.append({"role": "tool", "tool_call_id": m["tool_call_id"], "content": m["content"]})
        elif role == "user":
            text, imgs, _ = user_parts(messages, idx)
            if imgs:
                parts = [{"type": "text", "text": text}] + [
                    {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}} for mime, b64 in imgs]
                out.append({"role": "user", "content": parts})
            else:
                out.append({"role": "user", "content": text})
        else:
            out.append({"role": role, "content": m["content"]})
    return out


class OpenAICompatibleProvider(ModelProvider):
    def __init__(self, name: str, api_key: str | None, base_url: str, curated: list[str] | None = None, client: Any = None):
        self.name = name
        self._api_key = api_key
        self._base_url = base_url
        self._curated = curated or []
        self._client = client

    @property
    def client(self) -> Any:
        if self._client is None:
            from openai import OpenAI

            # Local servers (Ollama, LM Studio) ignore the key but the SDK requires a non-empty value.
            self._client = OpenAI(api_key=self._api_key or "not-needed", base_url=self._base_url)
        return self._client

    def capabilities(self, model: str) -> Capabilities:
        return Capabilities(
            tool_calling=True, parallel_tool_calls=True, temperature=True, reasoning_effort=False, verbosity=False,
            streaming=True, structured_outputs=False, vision=model_supports_vision(model),
            note="Generic OpenAI-compatible capabilities; tool-calling support depends on the model/server.",
        )  # fmt: skip

    def curated_models(self) -> list[ModelInfo]:
        return [ModelInfo(m, "curated") for m in self._curated]

    def list_models(self) -> list[ModelInfo]:
        try:
            data = self.client.models.list()
            ids = sorted({_get(m, "id") for m in getattr(data, "data", data)})
        except Exception as exc:
            raise OpenAIProvider._wrap(exc) from exc
        return [ModelInfo(i, "discovered") for i in ids]

    def embed(self, texts: list[str], model: str) -> list[list[float]]:
        try:
            resp = self.client.embeddings.create(model=model, input=texts)
        except Exception as exc:
            raise OpenAIProvider._wrap(exc) from exc
        return [list(_get(d, "embedding")) for d in resp.data]

    def generate(self, messages: list[dict[str, Any]], tools: list[ToolSpec], model: str,
                 params: dict[str, Any] | None = None, on_text: Callable[[str], None] | None = None) -> ModelResponse:  # fmt: skip
        params = {k: v for k, v in (params or {}).items() if v is not None}
        warnings = [f"'{k}' is not supported by {self.name}; ignored." for k in ("reasoning_effort", "verbosity") if k in params]
        kwargs: dict[str, Any] = {"model": model, "messages": to_chat_messages(messages)}
        if tools:
            kwargs["tools"] = [
                {"type": "function", "function": {"name": t.name, "description": t.description, "parameters": t.parameters}}
                for t in tools
            ]
        optional = {"temperature": params["temperature"]} if "temperature" in params else {}
        try:
            try:
                out = self._call(kwargs, optional, on_text)
            except Exception as exc:
                if optional and getattr(exc, "status_code", None) == 400:
                    warnings.append("Server rejected optional parameters; retried without them.")
                    out = self._call(kwargs, {}, on_text)
                else:
                    raise
        except ProviderError:
            raise
        except Exception as exc:
            raise OpenAIProvider._wrap(exc) from exc
        out.warnings = warnings
        return out

    def _call(self, kwargs: dict[str, Any], optional: dict[str, Any], on_text: Callable[[str], None] | None) -> ModelResponse:
        if on_text is None:
            return self._parse(self.client.chat.completions.create(**kwargs, **optional))
        try:
            stream = self.client.chat.completions.create(**kwargs, **optional, stream=True, stream_options={"include_usage": True})
        except Exception as exc:
            if getattr(exc, "status_code", None) != 400:
                raise
            stream = self.client.chat.completions.create(**kwargs, **optional, stream=True)  # server lacks stream_options
        text: list[str] = []
        calls: dict[int, dict[str, str]] = {}
        usage: Any = None
        for chunk in stream:
            usage = _get(chunk, "usage") or usage
            for ch in _get(chunk, "choices", []) or []:
                delta = _get(ch, "delta")
                if piece := _get(delta, "content"):
                    text.append(piece)
                    on_text(piece)
                for tc in _get(delta, "tool_calls", None) or []:
                    slot = calls.setdefault(_get(tc, "index", 0) or 0, {"id": "", "name": "", "args": ""})
                    slot["id"] = _get(tc, "id") or slot["id"]
                    fn = _get(tc, "function")
                    slot["name"] += _get(fn, "name") or ""
                    slot["args"] += _get(fn, "arguments") or ""
        tool_calls = [ToolCall(id=c["id"] or f"call_{i}", name=c["name"], raw_arguments=c["args"] or "{}") for i, c in sorted(calls.items())]
        return ModelResponse(text="".join(text), tool_calls=tool_calls, usage=self._usage(usage))

    @staticmethod
    def _usage(u: Any) -> Usage:
        if u is None:
            return Usage()
        details = _get(u, "prompt_tokens_details")
        return Usage(
            input_tokens=_get(u, "prompt_tokens", 0) or 0, output_tokens=_get(u, "completion_tokens", 0) or 0,
            total_tokens=_get(u, "total_tokens", 0) or 0,
            cached_tokens=(_get(details, "cached_tokens", 0) or 0) if details is not None else 0, reported=True,
        )  # fmt: skip

    @staticmethod
    def _parse(resp: Any) -> ModelResponse:
        choices = _get(resp, "choices", []) or []
        if not choices:
            raise ProviderError("Provider returned no choices.", "api_error")
        msg = _get(choices[0], "message")
        calls = [
            ToolCall(id=_get(tc, "id"), name=_get(_get(tc, "function"), "name", ""),
                     raw_arguments=_get(_get(tc, "function"), "arguments", "{}") or "{}")
            for tc in (_get(msg, "tool_calls", None) or [])
        ]  # fmt: skip
        return ModelResponse(text=_get(msg, "content", "") or "", tool_calls=calls, usage=OpenAICompatibleProvider._usage(_get(resp, "usage")))
