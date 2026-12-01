from __future__ import annotations

from collections import deque
from pathlib import Path
from typing import Any

import pytest

from cloudforge.config.settings import Mode, Settings
from cloudforge.hooks import HookManager
from cloudforge.logging.redaction import clear_registered_secrets
from cloudforge.policies import PolicyEngine
from cloudforge.providers.base import (
    Capabilities,
    ModelInfo,
    ModelProvider,
    ModelResponse,
    ProviderError,
    ToolCall,
    Usage,
)
from cloudforge.tools import ToolContext, default_registry


@pytest.fixture(autouse=True)
def isolated_home(tmp_path, monkeypatch):
    """Never touch the real ~/.cloudforge or real credentials."""
    monkeypatch.setenv("CLOUDFORGE_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    clear_registered_secrets()
    yield
    clear_registered_secrets()


@pytest.fixture
def ws(tmp_path) -> Path:
    d = tmp_path / "workspace"
    d.mkdir()
    return d


@pytest.fixture
def settings() -> Settings:
    return Settings(model="fake-model")


class FakeProvider(ModelProvider):
    """Scripted provider: each generate() pops the next response (or raises it if an exception)."""

    name = "fake"

    def __init__(self, script: list[Any] | None = None):
        self.script = deque(script or [])
        self.calls: list[dict[str, Any]] = []

    def capabilities(self, model: str) -> Capabilities:
        return Capabilities(temperature=True)

    def list_models(self) -> list[ModelInfo]:
        return [ModelInfo("fake-model", "discovered")]

    def generate(self, messages, tools, model, params=None) -> ModelResponse:
        self.calls.append({"messages": list(messages), "tools": tools, "model": model, "params": params})
        if not self.script:
            raise AssertionError("FakeProvider script exhausted")
        item = self.script.popleft()
        if isinstance(item, BaseException):
            raise item
        return item


def tool_call_resp(name: str, args: dict | str, text: str = "", call_id: str = "c1", tokens: int = 10) -> ModelResponse:
    import json

    raw = args if isinstance(args, str) else json.dumps(args)
    return ModelResponse(text=text, tool_calls=[ToolCall(call_id, name, raw)], usage=Usage(5, 5, tokens, 0, True))


def text_resp(text: str, tokens: int = 10) -> ModelResponse:
    return ModelResponse(text=text, usage=Usage(5, 5, tokens, 0, True))


@pytest.fixture
def make_runner(ws, settings):
    from cloudforge.agent import AgentRunner, RecordingUI

    def _make(script, mode: Mode = Mode.ASK, ui: RecordingUI | None = None, **overrides):
        for k, v in overrides.items():
            setattr(settings, k, v)
        provider = FakeProvider(script)
        ui = ui or RecordingUI()
        hooks = HookManager(ws, settings, notify=lambda m: ui.notice(m), user_dir=ws.parent / "home")
        runner = AgentRunner(provider, "fake-model", default_registry(), PolicyEngine(settings, ws, mode), hooks, settings, ws, ui)
        return runner, provider, ui

    return _make


@pytest.fixture
def ctx(ws, settings) -> ToolContext:
    return ToolContext(ws, settings)


__all__ = ["FakeProvider", "ProviderError", "text_resp", "tool_call_resp"]
