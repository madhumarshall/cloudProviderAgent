"""``cloudforge doctor`` diagnostics. Never reveals secret values."""

from __future__ import annotations

import importlib
import os
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path

from cloudforge import __version__
from cloudforge.config import credentials
from cloudforge.config.settings import ConfigError, config_path, home_dir, load_settings, resolve_workspace
from cloudforge.hooks import HookManager
from cloudforge.providers import PROVIDERS
from cloudforge.skills import SkillManager


@dataclass
class Check:
    name: str
    status: str  # ok | warn | fail
    detail: str


def run_doctor(workspace: str | Path | None = None) -> list[Check]:
    out: list[Check] = []
    add = lambda n, s, d: out.append(Check(n, s, d))  # noqa: E731

    add("CloudForge", "ok", f"version {__version__}")
    v = sys.version_info
    add("Python", "ok" if v >= (3, 11) else "fail", f"{v.major}.{v.minor}.{v.micro}" + ("" if v >= (3, 11) else " (3.11+ required)"))
    for mod in ("typer", "rich", "pydantic", "openai"):
        try:
            m = importlib.import_module(mod)
            add(f"package:{mod}", "ok", getattr(m, "__version__", "installed"))
        except Exception as exc:
            add(f"package:{mod}", "fail", f"not importable ({type(exc).__name__}); run: pip install -e .")
    add("keyring (optional)", "ok" if credentials.keyring_available() else "warn",
        "available" if credentials.keyring_available() else "not installed (optional: pip install keyring)")  # fmt: skip

    try:
        settings = load_settings()
        cp = config_path()
        add("config file", "ok" if cp.exists() else "warn", f"{cp}" + ("" if cp.exists() else " (not found; run 'cloudforge setup')"))
    except ConfigError as exc:
        add("config file", "fail", str(exc))
        return out
    add("home dir", "ok" if os.access(home_dir().parent, os.W_OK) else "warn", str(home_dir()))
    add("setup", "ok" if settings.setup_complete else "warn", "complete" if settings.setup_complete else "not run yet")

    ws = resolve_workspace(settings, workspace)
    add("workspace", "ok" if ws.is_dir() and os.access(ws, os.W_OK) else "fail", f"{ws}" + ("" if ws.is_dir() else " (missing)"))
    add("git", "ok" if shutil.which("git") else "warn", "found" if shutil.which("git") else "not on PATH (git tools unavailable)")

    if settings.provider in PROVIDERS:
        key, src = credentials.resolve_api_key(settings.provider, ws)
        add(f"provider:{settings.provider}", "ok", "implemented")
        add("credentials", "ok" if key else "warn", f"found via {src} (value hidden)" if key else
            f"none found; set {credentials.env_var_for(settings.provider)} or run 'cloudforge setup' (offline mode works)")  # fmt: skip
        if key and credentials.validate_key_format(settings.provider, key):
            add("key format", "warn", credentials.validate_key_format(settings.provider, key) or "")
    else:
        add(f"provider:{settings.provider}", "fail", "not implemented")
    add("model", "ok" if settings.model else "warn", settings.model or "not selected; run 'cloudforge models set <id>'")
    add("mode", "ok", settings.mode.value)

    if ws.is_dir():
        sm = SkillManager(ws, settings)
        sk = sm.discover()
        bad = [s.name for s in sk if s.problems]
        add("skills", "warn" if bad else "ok", f"{len(sk)} found" + (f"; invalid: {', '.join(bad)}" if bad else ""))
        hm = HookManager(ws, settings)
        badh = [h.name for h in hm.hooks if h.problems]
        add("hooks", "warn" if badh else "ok", f"{len(hm.hooks)} registered" + (f"; invalid: {', '.join(badh)}" if badh else ""))
    return out
