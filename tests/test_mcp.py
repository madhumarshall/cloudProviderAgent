from __future__ import annotations

import sys
from pathlib import Path

import pytest

from cloudforge.agent import AgentRunner, RecordingUI
from cloudforge.config import credentials
from cloudforge.config.settings import Mode
from cloudforge.hooks import HookManager
from cloudforge.logging.redaction import redact
from cloudforge.mcp import McpError, McpManager
from cloudforge.mcp.catalog import match_intent
from cloudforge.mcp.registry import search_registry, to_server_config
from cloudforge.mcp.store import FieldSpec, ServerConfig
from cloudforge.policies import PolicyEngine
from cloudforge.tools import PermissionLevel, ToolContext, default_registry
from conftest import FakeProvider, text_resp, tool_call_resp

FAKE = str(Path(__file__).parent / "fake_mcp_server.py")


class Prompter:
    def __init__(self, answers: dict[str, str]):
        self.answers, self.said, self.asked = answers, [], []

    def say(self, m):
        self.said.append(m)

    def secret(self, m):
        self.asked.append(m)
        return next(v for k, v in self.answers.items() if k in m)

    def text(self, m, default=""):
        return self.secret(m)

    def confirm(self, m, default=False):
        return False  # never persist to the real Windows registry in tests

    def choose(self, m, options, default):
        return default


def fake_server(**kw) -> ServerConfig:
    base = dict(id="fake", name="Fake", command=sys.executable, args=[FAKE], keywords=["fakedb"], trust_read_hints=True)
    return ServerConfig(**{**base, **kw})


@pytest.fixture
def mgr():
    m = McpManager(default_registry())
    yield m
    m.close_all()


def test_match_intent_specific_and_group():
    assert [e.id for e in match_intent("query my mongo collection")[1]] == ["mongodb"]
    ids = {e.id for e in match_intent("check the database")[1]}
    assert {"mysql", "postgres", "mongodb"} <= ids
    assert match_intent("refactor this function")[1] == []


def test_connect_registers_tools_with_permissions(mgr):
    mgr.add(fake_server())
    names = mgr.connect("fake")
    assert "mcp_fake__echo" in names
    reg = mgr.registry
    assert reg.get("mcp_fake__echo").permission == PermissionLevel.READ  # readOnlyHint trusted
    assert reg.get("mcp_fake__danger").permission == PermissionLevel.NETWORK  # no hint -> asks
    assert reg.get("mcp_fake__echo").spec().parameters["properties"]["text"]
    mgr.disconnect("fake")
    assert reg.get("mcp_fake__echo") is None


def test_untrusted_server_read_hint_not_honored(mgr):
    mgr.add(fake_server(trust_read_hints=False))
    mgr.connect("fake")
    assert mgr.registry.get("mcp_fake__echo").permission == PermissionLevel.NETWORK


def test_tool_call_and_error_results(mgr, ctx):
    mgr.add(fake_server())
    mgr.connect("fake")
    echo, boom = mgr.registry.get("mcp_fake__echo"), mgr.registry.get("mcp_fake__boom")
    args, err = echo.validate({"text": "hi"})
    assert err is None and echo.run(ctx, args).data["content"] == "echo:hi"
    res = boom.run(ctx, boom.validate({})[0])
    assert not res.ok and "kaboom" in res.error


def test_missing_runner_gives_helpful_error(mgr):
    mgr.add(fake_server(id="x", command="definitely-not-a-command-xyz"))
    with pytest.raises(McpError, match="not found"):
        mgr.connect("x")


def test_configure_uses_env_and_never_stores_values(mgr, monkeypatch):
    monkeypatch.delenv("FAKE_HOST", raising=False)
    monkeypatch.delenv("FAKE_PASS", raising=False)
    monkeypatch.setattr(credentials, "read_env_var", lambda v: __import__("os").environ.get(v))
    monkeypatch.setattr(credentials, "user_env_supported", lambda: False)
    srv = fake_server(fields=[FieldSpec(name="FAKE_HOST", label="Host"), FieldSpec(name="FAKE_PASS", label="Password", secret=True)])
    mgr.add(srv)
    assert [f.name for f in mgr.missing_fields(srv)] == ["FAKE_HOST", "FAKE_PASS"]
    ok, _ = mgr.configure(srv, Prompter({"Host": "db.local", "Password": "s3cretvalue99"}))
    assert ok and mgr.missing_fields(srv) == []
    assert "s3cretvalue99" not in (Path(__import__("os").environ["CLOUDFORGE_HOME"]) / "mcp.json").read_text()
    assert redact("pw s3cretvalue99") == "pw [REDACTED]" or "s3cretvalue99" not in redact("pw s3cretvalue99")
    mgr.connect("fake")
    tool = mgr.registry.get("mcp_fake__env")
    assert "host=db.local" in tool.run(ToolContext(Path("."), __import__("cloudforge.config.settings", fromlist=["Settings"]).Settings()), tool.validate({})[0]).data["content"]


def test_prepare_is_lazy_and_keyword_driven(mgr):
    mgr.add(fake_server())
    assert mgr.prepare("refactor my code") == []
    assert mgr.prepare("run a fakedb query") == ["fake"]


def test_suggest_skips_configured(mgr):
    assert mgr.suggest("query my mysql db")[1]
    mgr.add_catalog("mysql")
    assert mgr.suggest("query my mysql db")[1] == []


def test_registry_conversion_and_search():
    entry = {"server": {"name": "io.x/snow-flake", "description": "d", "version": "1.2",
                        "packages": [{"registryType": "npm", "identifier": "snow-mcp", "version": "1.2", "transport": {"type": "stdio"},
                                      "environmentVariables": [{"name": "SNOW_PASS", "isSecret": True, "isRequired": True}]}]}}
    cfg = to_server_config(entry)
    assert cfg.command == "npx" and cfg.args == ["-y", "snow-mcp@1.2"] and cfg.fields[0].secret and cfg.source == "registry"
    assert not cfg.trust_read_hints
    assert search_registry("snow", fetch=lambda url: {"servers": [entry]})[0].id == "snow-flake"
    with pytest.raises(ConnectionError):
        search_registry("x", fetch=lambda url: (_ for _ in ()).throw(OSError("down")))


def test_agent_enables_capability_then_uses_new_tool(ws, settings, mgr, monkeypatch):
    """Model discovers a gap, enables an MCP server mid-run, then calls its new tool on the next step."""
    monkeypatch.setenv("FAKE_HOST", "h")
    mgr.add(fake_server(id="fakedb"))
    provider = FakeProvider([
        tool_call_resp("find_capabilities", {"query": "fakedb"}, call_id="1"),
        tool_call_resp("enable_capability", {"server_id": "fakedb", "reason": "need db"}, call_id="2"),
        tool_call_resp("mcp_fakedb__echo", {"text": "hello"}, call_id="3"),
        text_resp("all done"),
    ])
    ui = RecordingUI(approve_all=True)
    hooks = HookManager(ws, settings, user_dir=ws.parent / "home")
    runner = AgentRunner(provider, "fake-model", mgr.registry, PolicyEngine(settings, ws, Mode.ASK), hooks, settings, ws, ui,
                         extras={"mcp": mgr, "prompter": Prompter({})})  # fmt: skip
    res = runner.run("check fakedb", [])
    assert res.final_text == "all done"
    assert any(r.tool == "enable_capability" for r in ui.requests)  # user approval was requested
    assert "mcp_fakedb__echo" not in [t.name for t in provider.calls[0]["tools"]]
    assert "mcp_fakedb__echo" in [t.name for t in provider.calls[2]["tools"]]  # appeared mid-run
    assert any("echo:hello" in str(m) for m in provider.calls[3]["messages"])


def test_enable_capability_denied_does_not_connect(ws, settings, mgr):
    mgr.add(fake_server(id="fakedb"))
    provider = FakeProvider([tool_call_resp("enable_capability", {"server_id": "fakedb", "reason": "r"}), text_resp("ok")])
    runner = AgentRunner(provider, "fake-model", mgr.registry, PolicyEngine(settings, ws, Mode.AUTO), HookManager(ws, settings, user_dir=ws.parent / "home"),
                         settings, ws, RecordingUI(approve_all=False), extras={"mcp": mgr, "prompter": Prompter({})})  # fmt: skip
    runner.run("x", [])
    assert not mgr.is_connected("fakedb")
