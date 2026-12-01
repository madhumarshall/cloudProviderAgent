"""The agent loop: model decision -> policy check -> tool execution -> observation -> repeat."""

from __future__ import annotations

import logging
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any

from cloudforge.agent.context import build_context
from cloudforge.agent.prompts import build_system_prompt
from cloudforge.agent.ui import AgentUI
from cloudforge.agent.usage import UsageTracker
from cloudforge.config.settings import Settings
from cloudforge.hooks import HookEvent, HookManager
from cloudforge.logging.redaction import redact
from cloudforge.memory import MemoryStore
from cloudforge.policies import Action, PolicyEngine
from cloudforge.providers.base import ModelProvider, ProviderError, ToolCall
from cloudforge.skills import Skill
from cloudforge.tools.base import Tool, ToolContext, ToolRegistry, ToolResult
from cloudforge.tools.undo import UndoStore
from cloudforge.tools.workspace import resolve_in_workspace

log = logging.getLogger("cloudforge.agent")
_TEST_CMD = re.compile(r"\b(pytest|unittest|mvn\w*\s+.*test|gradle\w*\s+.*test|npm\s+test|go\s+test|cargo\s+test|dotnet\s+test)\b", re.I)


class StopReason(str, Enum):
    COMPLETED = "completed"
    CANCELLED = "cancelled"
    MAX_ITERATIONS = "max_iterations"
    TIMEOUT = "timeout"
    BUDGET = "budget_exhausted"
    APPROVAL_DENIED = "approval_denied"
    PROVIDER_ERROR = "provider_error"
    REPEATED_FAILURES = "repeated_failures"
    HOOK_BLOCKED = "hook_blocked"


@dataclass
class RunResult:
    stop_reason: StopReason = StopReason.COMPLETED
    final_text: str = ""
    iterations: int = 0
    files_changed: list[str] = field(default_factory=list)
    commands: list[dict[str, Any]] = field(default_factory=list)
    failures: list[str] = field(default_factory=list)
    denied: list[str] = field(default_factory=list)
    capability_gaps: list[dict[str, Any]] = field(default_factory=list)
    tool_calls: int = 0
    error: str | None = None
    usage: UsageTracker = field(default_factory=UsageTracker)

    @property
    def tests_executed(self) -> list[dict[str, Any]]:
        return [c for c in self.commands if _TEST_CMD.search(c.get("command", ""))]

    @property
    def ok(self) -> bool:
        return self.stop_reason == StopReason.COMPLETED


class AgentRunner:
    def __init__(
        self,
        provider: ModelProvider,
        model: str,
        registry: ToolRegistry,
        policy: PolicyEngine,
        hooks: HookManager,
        settings: Settings,
        workspace: Path,
        ui: AgentUI | None = None,
        skills: list[Skill] | None = None,
        params: dict[str, Any] | None = None,
        cancel_event: threading.Event | None = None,
        extras: dict[str, Any] | None = None,
    ):
        self.provider, self.model, self.registry = provider, model, registry
        self.policy, self.hooks, self.settings = policy, hooks, settings
        self.workspace = workspace.resolve()
        self.ui = ui or AgentUI()
        self.skills = skills or []
        self.params = params or {}
        self.cancel_event = cancel_event or threading.Event()
        self.extras = extras or {}
        self.memory: MemoryStore = self.extras.setdefault("memory", MemoryStore())
        self.undo = UndoStore(self.workspace)
        self._warned: set[str] = set()
        self._used_fallback = False

    def cancel(self) -> None:
        self.cancel_event.set()

    # ------------------------------------------------------------------ run
    def run(self, goal: str, history: list[dict[str, Any]], images: list[str] | None = None) -> RunResult:
        """Run one goal. ``history`` (neutral messages, no system prompt) is extended in place."""
        res = RunResult()
        ctx = ToolContext(self.workspace, self.settings, extras=self.extras)
        start = time.monotonic()
        s = self.settings

        def stop(reason: StopReason, error: str | None = None) -> RunResult:
            res.stop_reason, res.error = reason, error
            res.capability_gaps = list(ctx.extras.get("capability_gaps", []))
            self.hooks.fire(HookEvent.ON_AGENT_STOP, {"reason": reason.value, "iterations": res.iterations})
            log.info("run stopped reason=%s iterations=%d tool_calls=%d", reason.value, res.iterations, res.tool_calls)
            return res

        if self.hooks.fire(HookEvent.BEFORE_AGENT_START, {"goal": redact(goal)}).blocked:
            return stop(StopReason.HOOK_BLOCKED, "blocked by before_agent_start hook")
        msg: dict[str, Any] = {"role": "user", "content": goal}
        if images:
            msg["images"] = list(images)
        history.append(msg)
        self.hooks.fire(HookEvent.AFTER_AGENT_START, {"goal": redact(goal)})

        allowed = s.allowed_tools or None
        fail_counts: dict[tuple[str, str], int] = {}
        consecutive_failures = 0

        try:
            while True:
                if self.cancel_event.is_set():
                    return stop(StopReason.CANCELLED)
                if res.iterations >= s.max_iterations:
                    return stop(StopReason.MAX_ITERATIONS, f"reached max_iterations={s.max_iterations}")
                if time.monotonic() - start > s.run_timeout_seconds:
                    return stop(StopReason.TIMEOUT, f"run exceeded {s.run_timeout_seconds}s")
                if s.max_total_tokens and res.usage.total_tokens >= s.max_total_tokens:
                    return stop(StopReason.BUDGET, f"token budget {s.max_total_tokens} reached")
                res.iterations += 1

                # Rebuilt every iteration: tools can be added mid-run (e.g. an MCP server the user just enabled).
                specs = self.registry.specs(allowed, s.denied_tools)
                context = build_context(self.workspace, s, self.memory)
                system = {"role": "system", "content": build_system_prompt(str(self.workspace), self.policy.mode, self.registry, self.skills, allowed, context)}
                if self.hooks.fire(HookEvent.BEFORE_MODEL_CALL, {"iteration": res.iterations, "model": self.model}).blocked:
                    return stop(StopReason.HOOK_BLOCKED, "blocked by before_model_call hook")
                streamed = False

                def on_delta(piece: str) -> None:
                    nonlocal streamed
                    streamed = True
                    self.ui.stream_text(piece)

                gen_kwargs: dict[str, Any] = {}
                if s.stream and self.ui.supports_stream and self.provider.capabilities(self.model).streaming:
                    gen_kwargs["on_text"] = on_delta
                try:
                    resp = self.provider.generate([system, *history], specs, self.model, self.params, **gen_kwargs)
                except ProviderError as exc:
                    if streamed:
                        self.ui.stream_end()
                    self.hooks.fire(HookEvent.ON_ERROR, {"error": redact(str(exc)), "kind": exc.kind})
                    fb = s.fallback_model
                    if exc.kind == "model_not_found" and fb and not self._used_fallback and fb != self.model:
                        self._used_fallback = True
                        self.ui.warn(f"Model '{self.model}' unavailable; switching to configured fallback '{fb}'.")
                        self.model = fb
                        res.iterations -= 1
                        continue
                    self.ui.warn(f"Provider error: {redact(str(exc))}")
                    return stop(StopReason.PROVIDER_ERROR, redact(str(exc)))
                if streamed:
                    self.ui.stream_end()
                res.usage.record(resp.usage)
                self.hooks.fire(HookEvent.AFTER_MODEL_CALL, {"iteration": res.iterations, "tool_calls": len(resp.tool_calls)})
                for w in resp.warnings:
                    if w not in self._warned:
                        self._warned.add(w)
                        self.ui.warn(w)

                if resp.text and not streamed:
                    self.ui.assistant_text(resp.text)
                msg: dict[str, Any] = {"role": "assistant", "content": resp.text}
                if resp.tool_calls:
                    msg["tool_calls"] = [{"id": c.id, "name": c.name, "arguments": c.raw_arguments} for c in resp.tool_calls]
                history.append(msg)

                if not resp.tool_calls:
                    res.final_text = resp.text
                    return stop(StopReason.COMPLETED)

                for i, call in enumerate(resp.tool_calls):
                    if self.cancel_event.is_set():
                        self._skip_remaining(history, resp.tool_calls[i:], "run cancelled")
                        return stop(StopReason.CANCELLED)
                    res.tool_calls += 1
                    result, halt = self._handle_call(call, ctx, res)
                    history.append({"role": "tool", "tool_call_id": call.id, "name": call.name,
                                    "content": result.to_observation(s.output_limit_chars)})  # fmt: skip
                    sig = (call.name, call.raw_arguments)
                    if result.ok:
                        consecutive_failures = 0
                    else:
                        consecutive_failures += 1
                        fail_counts[sig] = fail_counts.get(sig, 0) + 1
                        res.failures.append(f"{call.name}: {result.error}")
                    if halt:
                        self._skip_remaining(history, resp.tool_calls[i + 1 :], "run stopped")
                        return stop(halt, res.denied[-1] if halt == StopReason.APPROVAL_DENIED and res.denied else None)
                    if fail_counts.get(sig, 0) >= s.max_repeated_failures or consecutive_failures >= s.max_repeated_failures * 2:
                        self._skip_remaining(history, resp.tool_calls[i + 1 :], "run stopped")
                        return stop(StopReason.REPEATED_FAILURES, f"repeated failures (last: {call.name}: {result.error})")
        except KeyboardInterrupt:
            self.cancel_event.set()
            return stop(StopReason.CANCELLED)

    @staticmethod
    def _skip_remaining(history: list[dict[str, Any]], calls: list[ToolCall], why: str) -> None:
        """Every tool call needs an output message to keep the history valid for the API."""
        for c in calls:
            history.append({"role": "tool", "tool_call_id": c.id, "name": c.name,
                            "content": ToolResult(ok=False, error=f"not executed: {why}").to_observation()})  # fmt: skip

    # ------------------------------------------------------------ tool call
    def _handle_call(self, call: ToolCall, ctx: ToolContext, res: RunResult) -> tuple[ToolResult, StopReason | None]:
        def fail(msg: str, shown: str | None = None) -> tuple[ToolResult, None]:
            self.ui.tool_result(call.name, False, shown or msg)
            return ToolResult(ok=False, error=msg, summary=shown or msg), None

        tool: Tool | None = self.registry.get(call.name)
        s = self.settings
        if tool is None or (s.allowed_tools and tool.name not in s.allowed_tools) or tool.name in s.denied_tools:
            self.ui.tool_call(call.name or "?", "(unknown tool)")
            return fail(f"Unknown tool '{call.name}'. Available tools: {', '.join(self.registry.names())}")
        args, err = call.parse_arguments()
        if err or args is None:
            self.ui.tool_call(call.name, "(malformed arguments)")
            return fail(f"Malformed tool call: {err}")
        model, err = tool.validate(args)
        if err or model is None:
            self.ui.tool_call(call.name, "(invalid arguments)")
            return fail(err or "invalid arguments")

        desc = redact(tool.describe_action(model))[:200]
        self.ui.tool_call(call.name, desc)
        decision = self.policy.evaluate(tool, model, ctx.extras)
        if decision.action == Action.DENY:
            res.denied.append(f"{call.name}: {decision.reason}")
            return fail(f"Denied by policy: {decision.reason}", f"denied by policy ({decision.reason})")
        if decision.action == Action.ASK:
            preview = ""
            if tool.preview is not None:
                try:
                    preview = redact(tool.preview(ctx, model))
                except Exception:  # a failing preview must never block the approval itself
                    preview = ""
            if not self.ui.approve(self.policy.request_for(tool, decision, preview)):
                note = f"{call.name} ({desc}) - user denied approval"
                res.denied.append(note)
                self.ui.tool_result(call.name, False, "approval denied by user")
                result = ToolResult(ok=False, error="The user denied approval for this action. Do not retry it; explain or propose alternatives.")
                return result, (StopReason.APPROVAL_DENIED if s.stop_on_denial else None)

        payload = {"tool": call.name, "permission": tool.permission.value, "args": redact(tool.describe_action(model))}
        group = {"file_write": (HookEvent.BEFORE_FILE_WRITE, HookEvent.AFTER_FILE_WRITE),
                 "command": (HookEvent.BEFORE_COMMAND, HookEvent.AFTER_COMMAND)}.get(tool.hook_group or "")  # fmt: skip
        for ev in (HookEvent.BEFORE_TOOL_CALL, group[0] if group else None):
            if ev and (o := self.hooks.fire(ev, payload)).blocked:
                self.hooks.fire(HookEvent.ON_ERROR, {"tool": call.name, "error": f"blocked by hook: {redact(o.message)}"})
                return fail(f"Blocked by hook: {o.message}", f"blocked by hook ({o.message})")

        undo_id = self._snapshot(tool, model)
        result = self._execute(tool, model, ctx)
        if undo_id and not result.ok:
            self.undo.discard(undo_id)
        for ev in (group[1] if group else None, HookEvent.AFTER_TOOL_CALL):
            if ev:
                self.hooks.fire(ev, {**payload, "ok": result.ok, "summary": redact(result.summary)})
        if not result.ok:
            self.hooks.fire(HookEvent.ON_ERROR, {"tool": call.name, "error": redact(result.error or "")})

        for p in result.changed_paths:
            if p not in res.files_changed:
                res.files_changed.append(p)
        if tool.hook_group == "command" and isinstance(result.data, dict) and "command" in result.data:
            res.commands.append({"command": result.data["command"], "exit_code": result.data.get("exit_code"), "timed_out": result.data.get("timed_out", False)})
        self.ui.tool_result(call.name, result.ok, redact(result.summary or result.error or "")[:200])
        log.info("tool=%s ok=%s summary=%s", call.name, result.ok, redact(result.summary or result.error or "")[:200])
        return result, None

    def _snapshot(self, tool: Tool, args: Any) -> str | None:
        """Save the files a file-changing tool is about to touch so '/undo' can restore them."""
        if tool.hook_group != "file_write":
            return None
        try:
            return self.undo.record(tool.name, [resolve_in_workspace(self.workspace, t) for t in tool.targets(args)])
        except Exception as exc:  # undo is best effort and must not stop the work
            log.warning("undo snapshot failed for %s: %s", tool.name, exc)
            return None

    def _execute(self, tool: Tool, args: Any, ctx: ToolContext) -> ToolResult:
        timeout = tool.timeout or self.settings.tool_timeout_seconds
        if tool.hook_group == "command":
            timeout = max(timeout, self.settings.command_timeout_seconds * 10 + 5)
        ex = ThreadPoolExecutor(max_workers=1)
        try:
            return ex.submit(tool.run, ctx, args).result(timeout=timeout)
        except FutureTimeout:
            return ToolResult(ok=False, error=f"Tool '{tool.name}' timed out after {timeout}s", summary="timed out")
        finally:
            ex.shutdown(wait=False, cancel_futures=True)
