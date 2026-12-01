"""Python plugin tools: the agent can write a small Python tool for itself when no tool/skill/MCP fits.

A plugin is ``<workspace>/.cloudforge/plugins/<name>.py`` defining ``DESCRIPTION`` (str), ``SCHEMA`` (JSON schema of the
arguments), optional ``ENV`` (names of environment variables it may read) and ``run(args: dict) -> object``.
Plugins execute in a separate Python process with a minimal environment, a timeout, and ALWAYS need your approval.
"""

from __future__ import annotations

import ast
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from cloudforge.logging.redaction import redact
from cloudforge.tools.base import PermissionLevel, RiskAssessment, Tool, ToolContext, ToolRegistry, ToolResult

NAME_RE = re.compile(r"^[a-z][a-z0-9_]{1,40}$")
PLUGIN_PREFIX = "plugin_"
BASE_ENV = ("PATH", "SYSTEMROOT", "TEMP", "TMP", "HOME", "USERPROFILE", "LANG")
RUNNER = (
    "import sys, json, importlib.util\n"
    "spec = importlib.util.spec_from_file_location('cloudforge_plugin', sys.argv[1])\n"
    "m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)\n"
    "out = m.run(json.loads(sys.stdin.read() or '{}'))\n"
    "print(json.dumps(out, default=str))\n"
)


def plugin_dir(workspace: Path) -> Path:
    return workspace / ".cloudforge" / "plugins"


def read_plugin_meta(path: Path) -> dict[str, Any]:
    """Statically read DESCRIPTION/SCHEMA/ENV (never imports/executes the plugin)."""
    meta: dict[str, Any] = {}
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            if node.targets[0].id in ("DESCRIPTION", "SCHEMA", "ENV"):
                meta[node.targets[0].id] = ast.literal_eval(node.value)
    if not any(isinstance(n, ast.FunctionDef) and n.name == "run" for n in tree.body):
        raise ValueError("plugin must define run(args)")
    if not isinstance(meta.get("DESCRIPTION"), str) or not isinstance(meta.get("SCHEMA"), dict):
        raise ValueError("plugin must define DESCRIPTION (str) and SCHEMA (dict) as literals")
    return meta


class PluginArgs(BaseModel):
    model_config = {"extra": "allow"}


def _make_tool(path: Path, meta: dict[str, Any]) -> Tool:
    name = PLUGIN_PREFIX + path.stem
    env_names = [e for e in meta.get("ENV", []) if isinstance(e, str)]

    def run(ctx: ToolContext, a: PluginArgs) -> ToolResult:
        env = {k: os.environ[k] for k in (*BASE_ENV, *env_names) if k in os.environ}
        try:
            p = subprocess.run([sys.executable, "-c", RUNNER, str(path)], input=json.dumps(a.model_dump()), capture_output=True,
                               text=True, timeout=60, cwd=ctx.workspace, env=env)  # fmt: skip
        except subprocess.TimeoutExpired:
            return ToolResult(ok=False, error="plugin timed out after 60s")
        if p.returncode != 0:
            return ToolResult(ok=False, error=redact(p.stderr[-1500:]) or "plugin failed")
        return ToolResult(ok=True, summary=f"plugin {path.stem} finished", data={"output": redact(p.stdout[-15000:])})

    def assess(ctx: ToolContext, a: PluginArgs) -> RiskAssessment:
        return RiskAssessment("high", f"runs your plugin code {path.name} (env: {', '.join(env_names) or 'none'})", force_approval=True)

    return Tool(name, f"[plugin] {meta['DESCRIPTION']}", PluginArgs, run, "plugin", PermissionLevel.EXECUTE, assess=assess,
                describe=lambda a: f"run plugin {path.stem} with {json.dumps(a.model_dump())[:150]}", raw_schema=meta["SCHEMA"])  # fmt: skip


def builtin_plugin_dir() -> Path:
    return Path(__file__).resolve().parent.parent / "builtin_plugins"


def load_plugins(reg: ToolRegistry, workspace: Path) -> list[str]:
    """Register every valid plugin (shipped ones first, then the workspace's, which may override); invalid ones are skipped."""
    loaded: list[str] = []
    for d in (builtin_plugin_dir(), plugin_dir(workspace)):
        if not d.is_dir():
            continue
        for f in sorted(d.glob("*.py")):
            if f.name.startswith("_"):
                continue
            try:
                tool = _make_tool(f, read_plugin_meta(f))
                reg.register(tool, replace=True)
                loaded.append(tool.name)
            except Exception:
                continue
    return loaded


class CreatePluginArgs(BaseModel):
    name: str = Field(description="snake_case name, e.g. 'csv_stats'.")
    purpose: str
    code: str = Field(description="Full Python source defining DESCRIPTION, SCHEMA (JSON-schema dict), optional ENV list and run(args).")


def _create_assess(ctx: ToolContext, a: CreatePluginArgs) -> RiskAssessment:
    return RiskAssessment("high", "saves new Python code that will be executable as a tool (you approve every run too)", force_approval=True)


def create_python_tool(ctx: ToolContext, a: CreatePluginArgs) -> ToolResult:
    if not NAME_RE.match(a.name):
        return ToolResult(ok=False, error="name must match ^[a-z][a-z0-9_]{1,40}$")
    d = plugin_dir(ctx.workspace)
    path = d / f"{a.name}.py"
    if path.exists():
        return ToolResult(ok=False, error=f"plugin {a.name} already exists; choose another name")
    try:
        ast.parse(a.code)
    except SyntaxError as exc:
        return ToolResult(ok=False, error=f"syntax error: {exc}")
    d.mkdir(parents=True, exist_ok=True)
    path.write_text(a.code, encoding="utf-8")
    try:
        meta = read_plugin_meta(path)
        tool = _make_tool(path, meta)
    except Exception as exc:
        path.unlink(missing_ok=True)
        return ToolResult(ok=False, error=f"invalid plugin: {exc}")
    reg = ctx.extras.get("registry")
    if reg is not None:
        reg.register(tool, replace=True)
    return ToolResult(ok=True, summary=f"created plugin tool {tool.name}", data={"tool": tool.name, "path": str(path)},
                      changed_paths=[str(path.relative_to(ctx.workspace))])  # fmt: skip


def register(reg: ToolRegistry) -> None:
    reg.register(Tool("create_python_tool", "Write a small Python plugin tool when no tool/skill/MCP fits (e.g. custom parsing, a one-off API call). Needs approval; it appears as plugin_<name> on your next step.",
                      CreatePluginArgs, create_python_tool, "meta", PermissionLevel.WRITE, assess=_create_assess,
                      describe=lambda a: f"create Python plugin '{a.name}': {a.purpose[:100]}"))  # fmt: skip
