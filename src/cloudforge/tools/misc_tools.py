"""Read-only git tools, project/environment info, and capability-gap tools."""

from __future__ import annotations

import os
import platform
import shutil
import subprocess
import sys
from typing import Literal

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
from cloudforge.tools.workspace import resolve_in_workspace


def _git(ctx: ToolContext, args: list[str]) -> ToolResult:
    if not shutil.which("git"):
        return ToolResult(ok=False, error="git executable not found on PATH")
    limit = ctx.settings.output_limit_chars
    proc = subprocess.run(
        ["git", "--no-pager", *args], cwd=ctx.workspace, capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=30, env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
    )  # fmt: skip
    if proc.returncode != 0:
        return ToolResult(ok=False, error=redact(proc.stderr.strip() or f"git exited {proc.returncode}"))
    out = redact(proc.stdout)
    return ToolResult(ok=True, summary=f"git {args[0]} ok", data={"output": out[:limit]}, truncated=len(out) > limit)


class GitStatusArgs(BaseModel):
    pass


class GitDiffArgs(BaseModel):
    path: str | None = Field(None, description="Limit the diff to this path.")
    staged: bool = False


class GitLogArgs(BaseModel):
    max_count: int = Field(10, ge=1, le=100)
    path: str | None = None


def git_status(ctx: ToolContext, a: GitStatusArgs) -> ToolResult:
    return _git(ctx, ["status", "--short", "--branch"])


def git_diff(ctx: ToolContext, a: GitDiffArgs) -> ToolResult:
    args = ["diff", "--no-color"] + (["--staged"] if a.staged else [])
    if a.path:
        args += ["--", str(resolve_in_workspace(ctx.workspace, a.path))]
    return _git(ctx, args)


def git_log(ctx: ToolContext, a: GitLogArgs) -> ToolResult:
    args = ["log", f"--max-count={a.max_count}", "--oneline", "--decorate", "--no-color"]
    if a.path:
        args += ["--", str(resolve_in_workspace(ctx.workspace, a.path))]
    return _git(ctx, args)


class ProjectInfoArgs(BaseModel):
    pass


_MARKERS = {
    "pom.xml": "Maven (Java)", "build.gradle": "Gradle (Java/Kotlin)", "build.gradle.kts": "Gradle Kotlin DSL",
    "pyproject.toml": "Python (pyproject)", "requirements.txt": "Python (requirements)", "setup.py": "Python (setup.py)",
    "package.json": "Node.js", "go.mod": "Go", "Cargo.toml": "Rust", "Dockerfile": "Docker", ".git": "Git repository",
}  # fmt: skip


def project_info(ctx: ToolContext, a: ProjectInfoArgs) -> ToolResult:
    found = {m: d for m, d in _MARKERS.items() if (ctx.workspace / m).exists()}
    tools = {t: bool(shutil.which(t)) for t in ("git", "python", "java", "mvn", "gradle", "node", "npm")}
    top = sorted(p.name for p in ctx.workspace.iterdir())[:50]
    return ToolResult(ok=True, summary=f"workspace {ctx.workspace.name}: {', '.join(found.values()) or 'no known markers'}", data={
        "workspace": str(ctx.workspace), "markers": found, "top_level": top,
        "os": platform.platform(), "python": sys.version.split()[0], "executables_on_path": tools,
    })  # fmt: skip


class MissingCapabilityArgs(BaseModel):
    capability: str = Field(description="What you need but do not have (e.g. 'query a Postgres database').")
    why_needed: str
    proposal: str = Field(description="Proposed tool/skill/integration to fill the gap.")
    requires: list[Literal["install_dependency", "external_service", "side_effects", "none"]] = ["none"]


def report_missing_capability(ctx: ToolContext, a: MissingCapabilityArgs) -> ToolResult:
    ctx.extras.setdefault("capability_gaps", []).append(a.model_dump())
    return ToolResult(
        ok=True,
        summary=f"recorded capability gap: {a.capability}",
        data={"note": "Nothing was installed or enabled. The user must approve any proposed integration."},
    )


class DraftSkillArgs(BaseModel):
    name: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{1,40}$")
    description: str
    instructions: str
    keywords: list[str] = []


def _draft_assess(ctx: ToolContext, a: DraftSkillArgs) -> RiskAssessment:
    return RiskAssessment("medium", "saving new skill instructions (grants NO permissions)", force_approval=True)


def draft_skill(ctx: ToolContext, a: DraftSkillArgs) -> ToolResult:
    from cloudforge.skills import SkillManager

    mgr = SkillManager(ctx.workspace, ctx.settings)
    path = mgr.create(a.name, "project", description=a.description, instructions=a.instructions, keywords=a.keywords)
    return ToolResult(ok=True, summary=f"saved skill draft {a.name}", data={"path": str(path)},
                      changed_paths=[str(path.relative_to(ctx.workspace))])  # fmt: skip


def register(reg: ToolRegistry) -> None:
    R = PermissionLevel.READ
    reg.register(Tool("git_status", "Show git branch and working tree status (read-only).", GitStatusArgs, git_status, "git", R))
    reg.register(Tool("git_diff", "Show git diff of working tree or staged changes (read-only).", GitDiffArgs, git_diff, "git", R, ("path",)))
    reg.register(Tool("git_log", "Show recent git commits (read-only).", GitLogArgs, git_log, "git", R, ("path",)))
    reg.register(Tool("project_info", "Detect project type, build tools and environment info.", ProjectInfoArgs, project_info, "environment", R))
    reg.register(Tool("report_missing_capability", "Report a capability gap and propose a tool/skill/integration. Does not install anything.", MissingCapabilityArgs, report_missing_capability, "meta", R))
    reg.register(Tool("draft_skill", "Draft a new skill (instructions only) in the project skills folder. Needs approval.", DraftSkillArgs, draft_skill, "meta", PermissionLevel.WRITE, assess=_draft_assess,
                      describe=lambda a: f"save new skill '{a.name}' to .cloudforge/skills"))  # fmt: skip
