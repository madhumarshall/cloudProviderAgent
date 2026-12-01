"""Build the objects a run needs from settings (shared by the CLI and tests)."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from cloudforge.config import credentials
from cloudforge.config.settings import Mode, Settings, resolve_workspace
from cloudforge.hooks import HookManager
from cloudforge.policies import PolicyEngine
from cloudforge.providers import ModelProvider, build_provider, provider_needs_key
from cloudforge.skills import SkillManager
from cloudforge.tools import ToolRegistry, default_registry


@dataclass
class Runtime:
    settings: Settings
    workspace: Path
    registry: ToolRegistry
    policy: PolicyEngine
    hooks: HookManager
    skills: SkillManager
    provider: ModelProvider | None
    model: str | None
    key_source: str
    mcp: Any = None

def build_params(settings: Settings, provider: ModelProvider, model: str) -> tuple[dict[str, Any], list[str]]:
    """Return (params, notes) honoring only what the model supports; unsupported ones are disclosed."""
    caps = provider.capabilities(model)
    params: dict[str, Any] = {}
    notes: list[str] = []
    for name in ("temperature", "reasoning_effort", "verbosity"):
        val = getattr(settings, name)
        if val is None:
            continue
        if getattr(caps, name):
            params[name] = val
        else:
            notes.append(f"{name} is configured but not supported by {model}; it will be ignored.")
    return params, notes


def switch_workspace(rt: Runtime, path: str | Path, notify: Any = None) -> Path:
    """Re-point a live runtime at another folder (policy, hooks, skills and plugins follow). Raises NotADirectoryError."""
    from cloudforge.tools.plugin_tools import load_plugins

    ws = resolve_workspace(rt.settings, path)
    if not ws.is_dir():
        raise NotADirectoryError(f"Not a folder: {ws}")
    rt.workspace = ws
    rt.policy = PolicyEngine(rt.settings, ws, rt.policy.mode)
    rt.hooks = HookManager(ws, rt.settings, notify)
    rt.skills = SkillManager(ws, rt.settings)
    load_plugins(rt.registry, ws)
    return ws


def build_runtime(settings: Settings, workspace: str | Path | None = None, mode: Mode | None = None,
                  model: str | None = None, notify: Any = None, provider: ModelProvider | None = None) -> Runtime:  # fmt: skip
    ws = resolve_workspace(settings, workspace)
    if workspace is None and not ws.is_dir() and settings.workspace:
        if notify:
            notify(f"Configured workspace {ws} does not exist; using the current folder instead. Fix it with 'cloudforge setup'.")
        ws = resolve_workspace(settings.model_copy(update={"workspace": None}))
    if not ws.is_dir():
        raise NotADirectoryError(f"Workspace is not a directory: {ws}")
    key, source = credentials.resolve_api_key(settings.provider, ws)
    if provider is None and (key or not provider_needs_key(settings.provider)):
        provider = build_provider(settings.provider, key, settings)
    from cloudforge.mcp import McpManager

    registry = default_registry()
    from cloudforge.tools.plugin_tools import load_plugins

    load_plugins(registry, ws)
    return Runtime(        settings=settings, workspace=ws, registry=registry, policy=PolicyEngine(settings, ws, mode),
        hooks=HookManager(ws, settings, notify), skills=SkillManager(ws, settings),
        provider=provider, model=model or settings.model, key_source=source, mcp=McpManager(registry, notify),
    )  # fmt: skip
