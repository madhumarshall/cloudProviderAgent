"""Usage tracking. Only reports what the provider returned; cost only if the user supplied pricing."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from cloudforge.config.settings import home_dir
from cloudforge.providers.base import Usage


def load_pricing(path: Path | None = None) -> dict[str, dict[str, float]]:
    """User-supplied USD per 1M tokens: {"model": {"input": x, "output": y, "cached_input": z}}."""
    path = path or home_dir() / "pricing.json"
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


@dataclass
class UsageTracker:
    usage: Usage = field(default_factory=Usage)
    model_calls: int = 0
    calls_without_usage: int = 0

    def record(self, u: Usage) -> None:
        self.model_calls += 1
        if u.reported:
            self.usage.add(u)
        else:
            self.calls_without_usage += 1

    @property
    def total_tokens(self) -> int:
        return self.usage.total_tokens

    def estimate_cost(self, model: str, pricing: dict[str, dict[str, float]]) -> float | None:
        p = pricing.get(model)
        if not p or not self.usage.reported:
            return None
        cached = self.usage.cached_tokens
        uncached = max(self.usage.input_tokens - cached, 0)
        cost = uncached * p.get("input", 0) + cached * p.get("cached_input", p.get("input", 0)) + self.usage.output_tokens * p.get("output", 0)
        return cost / 1_000_000

    def summary(self) -> str:
        if not self.usage.reported:
            return f"{self.model_calls} model call(s); provider reported no token usage"
        u = self.usage
        extra = f", {self.calls_without_usage} call(s) without usage data" if self.calls_without_usage else ""
        return f"{self.model_calls} call(s); tokens in={u.input_tokens} out={u.output_tokens} total={u.total_tokens} cached={u.cached_tokens}{extra}"
