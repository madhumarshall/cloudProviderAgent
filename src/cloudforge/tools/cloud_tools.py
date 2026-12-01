"""Cloud tools: run aws / az / gcloud under the cloud policy, and report which clouds are installed and logged in."""

from __future__ import annotations

import subprocess
from typing import Literal

from pydantic import BaseModel, Field

from cloudforge.cloud import CLOUDS, cloud_env, find_cli
from cloudforge.cloud.policy import classify_cloud
from cloudforge.logging.redaction import redact
from cloudforge.tools.base import PermissionLevel, RiskAssessment, Tool, ToolContext, ToolRegistry, ToolResult

CloudName = Literal["aws", "azure", "gcp"]

WHOAMI = {
    "aws": ["sts", "get-caller-identity", "--output", "json"],
    "azure": ["account", "show", "--output", "json"],
    "gcp": ["auth", "list", "--format=json"],
}


class CloudCliArgs(BaseModel):
    cloud: CloudName = Field(description="aws -> the 'aws' CLI, azure -> 'az', gcp -> 'gcloud'.")
    args: list[str] = Field(description="Arguments AFTER the program name, one list item per argument, e.g. ['ec2','describe-instances','--region','us-east-1'].")
    timeout_seconds: int | None = Field(None, ge=1, le=600)


def _assess(ctx: ToolContext, a: CloudCliArgs) -> RiskAssessment:
    v = classify_cloud(a.cloud, a.args)
    if v.kind == "deny":
        return RiskAssessment("critical", f"blocked: {v.reason}", deny=True)
    if v.kind == "read":
        if ctx.settings.cloud_readonly_auto:
            return RiskAssessment("low", v.reason)
        return RiskAssessment("medium", v.reason, force_approval=True)
    level = "high" if v.kind == "secret" or "destructive" in v.reason else "medium"
    return RiskAssessment(level, v.reason, force_approval=True)


def _exec(ctx: ToolContext, cloud: str, args: list[str], timeout: int) -> subprocess.CompletedProcess[str] | ToolResult:
    exe = find_cli(cloud)
    if not exe:
        return ToolResult(ok=False, error=f"'{CLOUDS[cloud].cli}' is not installed or not on PATH. Install: {CLOUDS[cloud].install_hint}")
    try:
        return subprocess.run([exe, *args], cwd=ctx.workspace, capture_output=True, text=True, encoding="utf-8", errors="replace",
                              timeout=timeout, env=cloud_env(ctx.settings), stdin=subprocess.DEVNULL)  # fmt: skip
    except subprocess.TimeoutExpired:
        return ToolResult(ok=False, error=f"{CLOUDS[cloud].cli} timed out after {timeout}s and was killed")


def cloud_cli(ctx: ToolContext, a: CloudCliArgs) -> ToolResult:
    timeout = min(a.timeout_seconds or ctx.settings.command_timeout_seconds, ctx.settings.command_timeout_seconds * 5)
    out = _exec(ctx, a.cloud, a.args, timeout)
    if isinstance(out, ToolResult):
        return out
    limit = ctx.settings.output_limit_chars
    stdout, stderr = redact(out.stdout), redact(out.stderr)
    cmd = f"{CLOUDS[a.cloud].cli} {' '.join(a.args)}"[:100]
    hint = ""
    if out.returncode != 0 and any(s in stderr.lower() for s in ("expired", "not logged in", "unable to locate credentials", "az login", "gcloud auth login", "sso")):
        hint = " Looks like an authentication problem: ask the user to run /cloud login " + a.cloud
    return ToolResult(
        ok=out.returncode == 0, summary=f"exit {out.returncode}: {cmd}",
        error=None if out.returncode == 0 else f"command exited with code {out.returncode}.{hint}",
        truncated=len(stdout) > limit or len(stderr) > limit,
        data={"exit_code": out.returncode, "stdout": stdout[:limit], "stderr": stderr[:limit]},
    )  # fmt: skip


class CloudStatusArgs(BaseModel):
    cloud: CloudName | None = Field(None, description="Check one cloud; omit to check all.")


def cloud_status(ctx: ToolContext, a: CloudStatusArgs) -> ToolResult:
    report: dict[str, dict[str, object]] = {}
    for cid in ([a.cloud] if a.cloud else list(CLOUDS)):
        exe = find_cli(cid)
        entry: dict[str, object] = {"cli": CLOUDS[cid].cli, "installed": bool(exe)}
        if exe:
            out = _exec(ctx, cid, WHOAMI[cid], 25)
            if isinstance(out, ToolResult):
                entry.update(logged_in=False, detail=out.error)
            elif out.returncode == 0:
                entry.update(logged_in=True, identity=redact(out.stdout)[:600])
            else:
                entry.update(logged_in=False, detail=redact(out.stderr)[:300] or "not logged in (run /cloud login " + cid + ")")
        else:
            entry["install"] = CLOUDS[cid].install_hint
        report[cid] = entry
    return ToolResult(ok=True, summary="cloud status: " + ", ".join(f"{k}={'ok' if v.get('logged_in') else ('no-cli' if not v['installed'] else 'not logged in')}" for k, v in report.items()),
                      data={"clouds": report})  # fmt: skip


def register(reg: ToolRegistry) -> None:
    reg.register(Tool(
        "cloud_cli",
        "Run one aws / az / gcloud CLI command. Read-only calls (list/describe/get/show) run directly; anything that changes resources, "
        "reveals secrets, or is destructive needs user approval and some actions are blocked. Prefer --query/--filter/--max-items to keep output small.",
        CloudCliArgs, cloud_cli, "cloud", PermissionLevel.READ, assess=_assess,
        describe=lambda a: f"{CLOUDS[a.cloud].cli} {' '.join(a.args)}"[:300], hook_group="command",
    ))  # fmt: skip
    reg.register(Tool(
        "cloud_status", "Show which cloud CLIs are installed and whether you are logged in (account/subscription/project identity).",
        CloudStatusArgs, cloud_status, "cloud", PermissionLevel.READ,
        describe=lambda a: f"check cloud login status ({a.cloud or 'all'})",
    ))  # fmt: skip


__all__ = ["register"]
