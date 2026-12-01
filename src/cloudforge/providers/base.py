"""Provider-neutral model interface.

Conversation messages are plain dicts:
  {"role": "user", "content": str}
  {"role": "assistant", "content": str, "tool_calls": [{"id", "name", "arguments": str}]}
  {"role": "tool", "tool_call_id": str, "name": str, "content": str}
Adapters translate these to/from their API.
"""

from __future__ import annotations

import json
from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any


class ProviderError(Exception):
    """Raised for API/provider failures. ``kind`` helps the agent decide what to do."""

    def __init__(self, message: str, kind: str = "api_error", retryable: bool = False):
        super().__init__(message)
        self.kind = kind
        self.retryable = retryable


@dataclass
class ToolSpec:
    name: str
    description: str
    parameters: dict[str, Any]


@dataclass
class ToolCall:
    id: str
    name: str
    raw_arguments: str = "{}"

    def parse_arguments(self) -> tuple[dict[str, Any] | None, str | None]:
        """Return ``(args, error)``. Malformed JSON yields an error string, never raises."""
        raw = self.raw_arguments or "{}"
        try:
            val = json.loads(raw)
        except json.JSONDecodeError as exc:
            return None, f"Tool arguments are not valid JSON: {exc.msg} (at char {exc.pos})"
        if not isinstance(val, dict):
            return None, "Tool arguments must be a JSON object."
        return val, None


@dataclass
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    total_tokens: int = 0
    cached_tokens: int = 0
    reported: bool = False  # False when the provider returned no usage data

    def add(self, other: Usage) -> None:
        self.input_tokens += other.input_tokens
        self.output_tokens += other.output_tokens
        self.total_tokens += other.total_tokens
        self.cached_tokens += other.cached_tokens
        self.reported = self.reported or other.reported


@dataclass
class ModelResponse:
    text: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    usage: Usage = field(default_factory=Usage)
    warnings: list[str] = field(default_factory=list)


@dataclass
class Capabilities:
    tool_calling: bool = True
    parallel_tool_calls: bool = True
    temperature: bool = False
    reasoning_effort: bool = False
    verbosity: bool = False
    streaming: bool = False  # provider can stream text through generate(on_text=...)
    structured_outputs: bool = False
    vision: bool = False  # accepts image input (heuristic from the model name)
    note: str = ""

    def as_dict(self) -> dict[str, Any]:
        return self.__dict__.copy()


@dataclass
class ModelInfo:
    id: str
    source: str  # "discovered" or "curated"


class ModelProvider(ABC):
    """Interface every provider adapter implements."""

    name: str = "base"
    requires_api_key: bool = True

    @abstractmethod
    def capabilities(self, model: str) -> Capabilities: ...

    @abstractmethod
    def list_models(self) -> list[ModelInfo]:
        """Discover models from the provider API. Raise ProviderError on failure."""

    @abstractmethod
    def generate(
        self,
        messages: list[dict[str, Any]],
        tools: list[ToolSpec],
        model: str,
        params: dict[str, Any] | None = None,
        on_text: Callable[[str], None] | None = None,
    ) -> ModelResponse:
        """Return the model's reply. Providers with ``Capabilities.streaming`` call ``on_text(delta)`` as text arrives
        (the returned response still holds the full text and tool calls); others ignore ``on_text``."""
        ...

    def curated_models(self) -> list[ModelInfo]:
        return []

    def embed(self, texts: list[str], model: str) -> list[list[float]]:
        """Return one embedding vector per text. Providers that support it override this."""
        raise ProviderError(f"Provider '{self.name}' has no embeddings support in CloudForge.", "unsupported")

    def test_connection(self) -> str:
        """Minimal, cheapest check. Returns a human message or raises ProviderError."""
        self.list_models()
        return "Connection OK."
