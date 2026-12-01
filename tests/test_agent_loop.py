from __future__ import annotations

import json
import sys
import threading

from cloudforge.agent import RecordingUI, StopReason
from cloudforge.config.settings import Mode
from cloudforge.hooks import HookEvent, HookOutcome
from cloudforge.providers.base import ModelResponse, ProviderError, ToolCall, Usage
from conftest import text_resp, tool_call_resp


def run(runner, goal="do it"):
    hist: list = []
    return runner.run(goal, hist), hist


def test_model_drives_multi_step_tool_loop_dynamically(make_runner, ws):
    (ws / "notes.txt").write_text("alpha")
    runner, provider, ui = make_runner([
        tool_call_resp("list_files", {}, text="Plan: look around first.", call_id="1"),
        tool_call_resp("read_file", {"path": "notes.txt"}, call_id="2"),  # chosen AFTER seeing the listing
        text_resp("The file says alpha."),
    ])  # fmt: skip
    res, hist = run(runner)
    assert res.ok and res.iterations == 3 and res.tool_calls == 2 and res.final_text == "The file says alpha."
    # observation from step 1 is visible to the model at step 2
    second_call_msgs = provider.calls[1]["messages"]
    tool_msgs = [m for m in second_call_msgs if m["role"] == "tool"]
    assert "notes.txt" in tool_msgs[0]["content"]
    # system prompt (with tools) is sent, tool specs exposed
    assert second_call_msgs[0]["role"] == "system" and len(provider.calls[0]["tools"]) >= 13
    assert any(k == "text" and "Plan" in v for k, v in ui.events)


def test_multiple_tool_calls_in_one_response(make_runner, ws):
    (ws / "a.txt").write_text("A")
    (ws / "b.txt").write_text("B")
    two = ModelResponse(tool_calls=[ToolCall("x", "read_file", '{"path":"a.txt"}'), ToolCall("y", "read_file", '{"path":"b.txt"}')], usage=Usage(1, 1, 2, 0, True))
    runner, provider, _ = make_runner([two, text_resp("done")])
    res, hist = run(runner)
    assert res.ok and [m["tool_call_id"] for m in hist if m["role"] == "tool"] == ["x", "y"]


def test_approval_granted_executes_write(make_runner, ws):
    runner, _, ui = make_runner([tool_call_resp("write_file", {"path": "out.txt", "content": "hi"}), text_resp("ok")], ui=RecordingUI(approve_all=True))
    res, _ = run(runner)
    assert res.ok and (ws / "out.txt").read_text() == "hi" and res.files_changed == ["out.txt"]
    assert ui.requests[0].tool == "write_file" and ui.requests[0].targets == ["out.txt"]


def test_approval_denied_stops_run_and_does_not_execute(make_runner, ws):
    runner, _, ui = make_runner([tool_call_resp("write_file", {"path": "out.txt", "content": "hi"}), text_resp("never reached")])
    res, hist = run(runner)
    assert res.stop_reason == StopReason.APPROVAL_DENIED and not (ws / "out.txt").exists()
    assert res.denied and hist[-1]["role"] == "tool"  # history stays valid


def test_denial_can_continue_when_configured(make_runner, ws):
    runner, _, _ = make_runner([tool_call_resp("write_file", {"path": "o", "content": "x"}), text_resp("Understood, not writing.")], stop_on_denial=False)
    res, _ = run(runner)
    assert res.ok and res.final_text.startswith("Understood")


def test_plan_mode_never_executes_changes(make_runner, ws):
    runner, _, ui = make_runner([tool_call_resp("write_file", {"path": "o", "content": "x"}), text_resp("Plan: write o.")], mode=Mode.PLAN, ui=RecordingUI(approve_all=True))
    res, _ = run(runner)
    assert res.ok and not (ws / "o").exists() and not ui.requests and any("PLAN mode" in d for d in res.denied)


def test_auto_mode_runs_without_prompt_but_blocks_dangerous(make_runner, ws):
    runner, _, ui = make_runner([
        tool_call_resp("write_file", {"path": "o.txt", "content": "x"}, call_id="1"),
        tool_call_resp("run_command", {"command": "rm -rf /"}, call_id="2"),
        text_resp("done"),
    ], mode=Mode.AUTO)  # fmt: skip
    res, _ = run(runner)
    assert (ws / "o.txt").exists() and not ui.requests
    assert res.ok and any("blocked" in d.lower() for d in res.denied)


def test_workspace_escape_denied_by_policy_in_loop(make_runner, ws, tmp_path):
    runner, _, _ = make_runner([tool_call_resp("write_file", {"path": "../evil.txt", "content": "x"}), text_resp("ok")], mode=Mode.AUTO)
    res, _ = run(runner)
    assert not (tmp_path / "evil.txt").exists() and any("workspace" in d for d in res.denied)


def test_unknown_tool_reported_and_model_recovers(make_runner):
    runner, provider, _ = make_runner([tool_call_resp("teleport", {}), text_resp("sorry")])
    res, hist = run(runner)
    obs = json.loads(next(m for m in hist if m["role"] == "tool")["content"])
    assert not obs["ok"] and "Unknown tool" in obs["error"] and "read_file" in obs["error"] and res.ok


def test_malformed_json_and_invalid_args_become_observations(make_runner):
    runner, _, _ = make_runner([tool_call_resp("read_file", "{bad json", call_id="1"), tool_call_resp("read_file", {"wrong": 1}, call_id="2"), text_resp("fine")])
    res, hist = run(runner)
    errs = [json.loads(m["content"])["error"] for m in hist if m["role"] == "tool"]
    assert "Malformed" in errs[0] and "Invalid arguments" in errs[1] and res.ok


def test_tool_failure_recovery(make_runner, ws):
    (ws / "real.txt").write_text("data")
    runner, _, _ = make_runner([tool_call_resp("read_file", {"path": "missing.txt"}, call_id="1"), tool_call_resp("read_file", {"path": "real.txt"}, call_id="2"), text_resp("got data")])
    res, _ = run(runner)
    assert res.ok and len(res.failures) == 1


def test_repeated_identical_failures_stop_run(make_runner):
    same = lambda i: tool_call_resp("read_file", {"path": "nope.txt"}, call_id=str(i))  # noqa: E731
    runner, provider, _ = make_runner([same(i) for i in range(10)], max_repeated_failures=3)
    res, _ = run(runner)
    assert res.stop_reason == StopReason.REPEATED_FAILURES and len(provider.calls) == 3


def test_iteration_limit(make_runner, ws):
    (ws / "a").write_text("x")
    runner, provider, _ = make_runner([tool_call_resp("list_files", {}, call_id=str(i)) for i in range(10)], max_iterations=3)
    res, _ = run(runner)
    assert res.stop_reason == StopReason.MAX_ITERATIONS and res.iterations == 3 and len(provider.calls) == 3


def test_run_timeout(make_runner, monkeypatch):
    import cloudforge.agent.loop as loop

    t = iter([0, 0, 100, 100, 100, 100])
    monkeypatch.setattr(loop.time, "monotonic", lambda: next(t))
    runner, _, _ = make_runner([tool_call_resp("list_files", {}), text_resp("x")], run_timeout_seconds=5)
    res, _ = run(runner)
    assert res.stop_reason == StopReason.TIMEOUT


def test_tool_timeout_is_enforced(make_runner, monkeypatch):
    import time

    from cloudforge.tools import default_registry

    reg = default_registry()
    orig = reg.get("list_files")
    monkeypatch.setattr(orig, "func", lambda c, a: (time.sleep(3), None)[1])
    runner, _, _ = make_runner([tool_call_resp("list_files", {}), text_resp("ok")], tool_timeout_seconds=1)
    runner.registry = reg
    res, hist = run(runner)
    assert any("timed out" in f for f in res.failures)


def test_cancellation_before_and_during_run(make_runner):
    runner, provider, _ = make_runner([text_resp("x")])
    runner.cancel()
    res, _ = run(runner)
    assert res.stop_reason == StopReason.CANCELLED and not provider.calls

    ev = threading.Event()
    runner, provider, _ = make_runner([tool_call_resp("list_files", {}), text_resp("never")])
    runner.cancel_event = ev
    orig = runner._handle_call
    runner._handle_call = lambda *a, **k: (ev.set(), orig(*a, **k))[1]
    res, hist = run(runner)
    assert res.stop_reason == StopReason.CANCELLED and len(provider.calls) == 1


def test_keyboard_interrupt_is_cancellation(make_runner):
    runner, _, _ = make_runner([KeyboardInterrupt()])
    res, _ = run(runner)
    assert res.stop_reason == StopReason.CANCELLED


def test_provider_error_stops_cleanly_and_redacts(make_runner):
    runner, _, ui = make_runner([ProviderError("boom sk-abcdefghijklmnopqrstuvwx", "api_error")])
    res, _ = run(runner)
    assert res.stop_reason == StopReason.PROVIDER_ERROR and "sk-abcdefghijklmnopqrstuvwx" not in (res.error or "")


def test_fallback_model_only_when_configured_and_disclosed(make_runner):
    runner, provider, ui = make_runner([ProviderError("nf", "model_not_found"), text_resp("hello")], fallback_model="backup-model")
    res, _ = run(runner)
    assert res.ok and provider.calls[1]["model"] == "backup-model" and any("fallback" in v for k, v in ui.events if k == "warn")
    runner, provider, _ = make_runner([ProviderError("nf", "model_not_found")], fallback_model=None)
    res, _ = run(runner)
    assert res.stop_reason == StopReason.PROVIDER_ERROR  # no silent switch


def test_token_budget_stops_run(make_runner):
    runner, provider, _ = make_runner([tool_call_resp("list_files", {}, tokens=100), text_resp("x")], max_total_tokens=50)
    res, _ = run(runner)
    assert res.stop_reason == StopReason.BUDGET and len(provider.calls) == 1


def test_usage_tracking_and_no_fabrication(make_runner):
    runner, _, _ = make_runner([tool_call_resp("list_files", {}, tokens=10), text_resp("x", tokens=7)])
    res, _ = run(runner)
    assert res.usage.total_tokens == 17 and res.usage.model_calls == 2
    assert res.usage.estimate_cost("fake-model", {}) is None  # no pricing => no estimate
    assert res.usage.estimate_cost("fake-model", {"fake-model": {"input": 1.0, "output": 2.0}}) is not None
    from cloudforge.agent.usage import UsageTracker

    t = UsageTracker()
    t.record(Usage())  # provider returned nothing
    assert "no token usage" in t.summary()


def test_commands_and_tests_tracked_in_summary(make_runner, ws):
    cmd = f'"{sys.executable}" -c "print(1)"'
    runner, _, _ = make_runner([tool_call_resp("run_command", {"command": cmd}), text_resp("ran")], mode=Mode.ASK, ui=RecordingUI(approve_all=True))
    res, _ = run(runner)
    assert res.commands and res.commands[0]["exit_code"] == 0


def test_hooks_fire_in_lifecycle_and_can_block_tools(make_runner, ws):
    runner, _, ui = make_runner([tool_call_resp("write_file", {"path": "a", "content": "x"}), text_resp("ok")], mode=Mode.AUTO)
    seen: list[str] = []
    for ev in HookEvent:
        runner.hooks.register(f"rec-{ev.value}", ev, lambda e, p, seen=seen: seen.append(e.value))
    runner.hooks.register("blocker", HookEvent.BEFORE_FILE_WRITE, lambda e, p: HookOutcome(True, "policy says no"))
    res, _ = run(runner)
    assert not (ws / "a").exists() and any("hook" in f.lower() for f in res.failures)
    for must in ("before_agent_start", "after_agent_start", "before_model_call", "after_model_call", "before_tool_call", "before_file_write", "on_error", "on_agent_stop"):
        assert must in seen, must


def test_after_file_write_and_command_hooks_fire(make_runner, ws):
    runner, _, _ = make_runner([tool_call_resp("write_file", {"path": "a", "content": "x"}), text_resp("ok")], mode=Mode.AUTO)
    seen: list[str] = []
    runner.hooks.register("w", HookEvent.AFTER_FILE_WRITE, lambda e, p: seen.append(e.value))
    run(runner)
    assert seen == ["after_file_write"] and (ws / "a").exists()


def test_final_secret_never_appears_in_observation(make_runner, ws):
    (ws / "c.properties").write_text("client.secret=VerySecretValue999")
    runner, _, _ = make_runner([tool_call_resp("read_file", {"path": "c.properties"}), text_resp("ok")])
    _, hist = run(runner)
    assert all("VerySecretValue999" not in json.dumps(m) for m in hist)


def test_multi_turn_history_preserved(make_runner):
    runner, provider, _ = make_runner([text_resp("first"), text_resp("second")])
    hist: list = []
    runner.run("one", hist)
    runner.run("two", hist)
    assert [m["role"] for m in hist] == ["user", "assistant", "user", "assistant"]
    assert provider.calls[1]["messages"][1]["content"] == "one"
