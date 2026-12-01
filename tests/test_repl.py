from __future__ import annotations

from types import SimpleNamespace

from rich.console import Console

from cloudforge.config.settings import Mode, Settings
from cloudforge.mcp import McpManager
from cloudforge.repl import Repl
from cloudforge.skills import SkillManager
from cloudforge.tools import default_registry


def make_repl(ws, calls):
    reg = default_registry()
    st = Settings(model="m")
    rt = SimpleNamespace(settings=st, model="m", workspace=ws, provider=object(), key_source="environment variable OPENAI_API_KEY",
                         policy=SimpleNamespace(mode=Mode.ASK), skills=SkillManager(ws, st), mcp=McpManager(reg), registry=reg)  # fmt: skip
    sess = SimpleNamespace(id="s1", usage={"input_tokens": 10, "output_tokens": 5, "total_tokens": 15, "cached_tokens": 0}, runs=1)
    con = Console(record=True, width=200)
    repl = Repl(rt, None, sess, con, None, execute=lambda g, s, f, sk=None: calls.append((g, sk)), report=lambda r: None, on_new=lambda: sess)
    return repl, con


def test_skill_slash_command_activates_and_runs_with_goal(ws):
    calls: list = []
    repl, con = make_repl(ws, calls)
    repl.command("/aws")
    assert "aws" in repl.active_skills
    repl.command("/python-development fix the bug")
    assert repl.pending_goal == ("fix the bug", ["python-development"])
    repl.command("/skills clear")
    assert not repl.active_skills


def test_status_and_usage_never_show_key_and_are_honest_about_credits(ws, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-secret-value-123456")
    repl, con = make_repl(ws, [])
    repl.command("/status")
    repl.command("/usage")
    out = con.export_text()
    assert "found via environment variable OPENAI_API_KEY" in out and "sk-secret" not in out
    assert "total=15" in out and "does not expose your balance" in out


def test_unknown_command(ws):
    repl, con = make_repl(ws, [])
    assert repl.command("/nope") is True
    assert "Unknown command" in con.export_text()


def test_switch_workspace_repoints_runtime(ws, tmp_path):
    from cloudforge.runtime import build_runtime, switch_workspace

    other = tmp_path / "other"
    other.mkdir()
    rt = build_runtime(Settings(model="m"), ws, Mode.AUTO, provider=object())
    assert switch_workspace(rt, other) == other.resolve()
    assert rt.workspace == other.resolve() and rt.policy.mode == Mode.AUTO
    import pytest

    with pytest.raises(NotADirectoryError):
        switch_workspace(rt, other / "missing")


def test_disable_skill_and_tool_are_saved(ws):
    repl, con = make_repl(ws, [])
    repl.command("/skills disable docker")
    repl.command("/tools disable run_command")
    assert "docker" in repl.rt.settings.disabled_skills and "run_command" in repl.rt.settings.denied_tools
    assert all(s.name != "docker" for s, _ in repl.rt.skills.select("write a Dockerfile and docker compose"))
    repl.command("/tools enable run_command")
    assert "run_command" not in repl.rt.settings.denied_tools


def test_compact_and_context(ws):
    repl, con = make_repl(ws, [])
    repl.store = None
    repl.session.messages = [
        {"role": "user", "content": "a"}, {"role": "tool", "content": "x" * 2000, "tool_call_id": "1"},
        {"role": "user", "content": "b"},
    ]
    repl.command("/compact")
    assert len(repl.session.messages[1]["content"]) < 500
    repl.command("/context")
    assert "messages" in con.export_text()
