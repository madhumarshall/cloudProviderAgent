"""Terminal command execution tool (no shell, policy-classified, bounded)."""

from __future__ import annotations

import os
import re
import shlex
import shutil
import subprocess

from pydantic import BaseModel, Field

from cloudforge.logging.redaction import redact
from cloudforge.tools.base import (
    PermissionLevel,
    RiskAssessment,
    Tool,
    ToolContext,
    ToolRegistry,
    ToolResult,
)
from cloudforge.tools.command_policy import classify
from cloudforge.tools.workspace import rel, resolve_in_workspace

_SECRET_ENV = re.compile(r"(KEY|TOKEN|SECRET|PASSWORD|PASSWD|CREDENTIAL)", re.I)


class RunCommandArgs(BaseModel):
    command: str = Field(description="One program with plain arguments, e.g. 'pytest -q'. No pipes/redirects/&&; no shell.")
    cwd: str = Field(".", description="Working directory inside the workspace.")
    timeout_seconds: int | None = Field(None, ge=1, le=3600)


def split_command(command: str) -> list[str]:
    return shlex.split(command, posix=(os.name != "nt")) if command.strip() else []


def _assess(ctx: ToolContext, a: RunCommandArgs) -> RiskAssessment:
    try:
        argv = split_command(a.command)
    except ValueError as exc:
        return RiskAssessment("high", f"cannot parse command: {exc}", deny=True)
    v = classify(argv, ctx.settings)
    if v.level == "deny":
        return RiskAssessment("critical", f"blocked: {v.reason}", deny=True)
    if v.level == "approval":
        return RiskAssessment("high", v.reason, force_approval=True)
    return RiskAssessment("medium", v.reason, auto_eligible=True)


def run_command(ctx: ToolContext, a: RunCommandArgs) -> ToolResult:
    argv = [x.strip('"') if os.name == "nt" else x for x in split_command(a.command)]
    cwd = resolve_in_workspace(ctx.workspace, a.cwd)
    exe = shutil.which(argv[0], path=None)
    if not exe:
        return ToolResult(ok=False, error=f"Executable not found on PATH: {argv[0]}")
    timeout = min(a.timeout_seconds or ctx.settings.command_timeout_seconds, ctx.settings.command_timeout_seconds * 10)
    limit = ctx.settings.output_limit_chars
    env = {k: v for k, v in os.environ.items() if not _SECRET_ENV.search(k)}
    try:
        proc = subprocess.run([exe, *argv[1:]], cwd=cwd, capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=timeout, env=env, stdin=subprocess.DEVNULL)  # fmt: skip
    except subprocess.TimeoutExpired:
        return ToolResult(ok=False, error=f"Command timed out after {timeout}s and was killed", data={"command": a.command, "timed_out": True})
    out, err = redact(proc.stdout), redact(proc.stderr)
    truncated = len(out) > limit or len(err) > limit
    return ToolResult(
        ok=proc.returncode == 0,
        summary=f"exit {proc.returncode}: {a.command[:80]}",
        error=None if proc.returncode == 0 else f"command exited with code {proc.returncode}",
        truncated=truncated,
        data={"command": a.command, "cwd": rel(ctx.workspace, cwd), "exit_code": proc.returncode,
              "stdout": out[:limit], "stderr": err[:limit]},
    )  # fmt: skip


def register(reg: ToolRegistry) -> None:
    reg.register(Tool(
        "run_command",
        "Run one program in the workspace (no shell). Timeouts, output limits and a command policy apply; "
        "unknown or risky commands need user approval and dangerous ones are blocked.",
        RunCommandArgs, run_command, "terminal", PermissionLevel.EXECUTE, ("cwd",), assess=_assess,
        describe=lambda a: f"run: {a.command}  (cwd={a.cwd})", hook_group="command",
    ))  # fmt: skip
