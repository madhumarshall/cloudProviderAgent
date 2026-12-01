"""Lifecycle hooks.

Sources: builtin (Python), user (~/.cloudforge/hooks.json) and project (<workspace>/.cloudforge/hooks.json).
Command hooks receive the redacted event payload as JSON on stdin. For ``before_*`` events a
non-zero exit (or timeout/crash) BLOCKS the action (fail closed). Hooks can only block or
annotate - they cannot approve actions or widen permissions. Command hooks are screened by the
same command policy as the terminal tool; project hooks run only after explicit trust.
"""

from __future__ import annotations

import hashlib
import json
import logging
import shutil
import subprocess
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any

from cloudforge.config.settings import Settings, home_dir
from cloudforge.logging.redaction import redact, redact_obj
from cloudforge.tools.command_policy import classify

log = logging.getLogger("cloudforge.hooks")


class HookEvent(str, Enum):
    BEFORE_AGENT_START = "before_agent_start"
    AFTER_AGENT_START = "after_agent_start"
    BEFORE_MODEL_CALL = "before_model_call"
    AFTER_MODEL_CALL = "after_model_call"
    BEFORE_TOOL_CALL = "before_tool_call"
    AFTER_TOOL_CALL = "after_tool_call"
    BEFORE_FILE_WRITE = "before_file_write"
    AFTER_FILE_WRITE = "after_file_write"
    BEFORE_COMMAND = "before_command"
    AFTER_COMMAND = "after_command"
    ON_ERROR = "on_error"
    ON_AGENT_STOP = "on_agent_stop"


@dataclass
class HookOutcome:
    blocked: bool = False
    message: str = ""


Callback = Callable[[HookEvent, dict[str, Any]], HookOutcome | None]


@dataclass
class HookDef:
    name: str
    event: HookEvent | str
    scope: str  # builtin | user | project
    command: list[str] | None = None
    callback: Callback | None = None
    timeout: int = 10
    description: str = ""
    enabled: bool = True
    source: str = ""
    problems: list[str] = field(default_factory=list)

    @property
    def blocking_event(self) -> bool:
        return isinstance(self.event, HookEvent) and self.event.value.startswith("before_")


def _audit(event: HookEvent, payload: dict[str, Any]) -> None:
    log.info("event=%s payload=%s", event.value, json.dumps(payload, default=str)[:500])


def trust_store_path() -> Path:
    return home_dir() / "trusted_hooks.json"


def file_hash(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class HookManager:
    def __init__(self, workspace: Path, settings: Settings, notify: Callable[[str], None] | None = None,
                 user_dir: Path | None = None):  # fmt: skip
        self.workspace = workspace
        self.settings = settings
        self.notify = notify or (lambda m: None)
        self.user_file = (user_dir or home_dir()) / "hooks.json"
        self.project_file = workspace / ".cloudforge" / "hooks.json"
        self.hooks: list[HookDef] = []
        self.reload()

    # ---- loading ------------------------------------------------------------
    def reload(self) -> None:
        self.hooks = [
            HookDef("audit-log", e, "builtin", callback=lambda ev, p: (_audit(ev, p), None)[1],
                    description="Write every lifecycle event to the (redacted) log.")
            for e in (HookEvent.BEFORE_TOOL_CALL, HookEvent.AFTER_TOOL_CALL, HookEvent.ON_ERROR, HookEvent.ON_AGENT_STOP)
        ]  # fmt: skip
        self._load_file(self.user_file, "user")
        self._load_file(self.project_file, "project")
        for h in self.hooks:
            h.enabled = h.name not in self.settings.disabled_hooks

    def _load_file(self, path: Path, scope: str) -> None:
        if not path.exists():
            return
        try:
            entries = json.loads(path.read_text(encoding="utf-8")).get("hooks", [])
        except (json.JSONDecodeError, OSError, AttributeError) as exc:
            self.hooks.append(HookDef(f"{scope}-invalid-file", "invalid", scope, source=str(path), problems=[f"cannot parse: {exc}"]))
            return
        for e in entries:
            probs: list[str] = []
            name = str(e.get("name", ""))
            try:
                event: HookEvent | str = HookEvent(e.get("event"))
            except ValueError:
                event = str(e.get("event"))
                probs.append(f"unknown event '{event}'")
            cmd = e.get("command")
            if not name:
                probs.append("missing name")
            if not (isinstance(cmd, list) and cmd and all(isinstance(c, str) for c in cmd)):
                probs.append("'command' must be a non-empty list of strings (no shell)")
                cmd = None
            elif classify(cmd, self.settings).level == "deny":
                probs.append(f"command blocked by command policy: {classify(cmd, self.settings).reason}")
            timeout = e.get("timeout", 10)
            if not isinstance(timeout, int) or not 1 <= timeout <= 120:
                probs.append("timeout must be an integer 1-120")
                timeout = 10
            self.hooks.append(HookDef(name or f"{scope}-unnamed", event, scope, command=cmd, timeout=timeout,
                                      description=str(e.get("description", "")), source=str(path), problems=probs))  # fmt: skip

    # ---- registration / inspection ------------------------------------------
    def register(self, name: str, event: HookEvent, callback: Callback, scope: str = "builtin") -> HookDef:
        h = HookDef(name, event, scope, callback=callback, enabled=name not in self.settings.disabled_hooks)
        self.hooks.append(h)
        return h

    def get(self, name: str) -> list[HookDef]:
        return [h for h in self.hooks if h.name == name]

    def is_project_trusted(self) -> bool:
        if not self.project_file.exists():
            return False
        try:
            store = json.loads(trust_store_path().read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return False
        return store.get(str(self.project_file.resolve())) == file_hash(self.project_file)

    def trust_project(self) -> None:
        store: dict[str, str] = {}
        p = trust_store_path()
        if p.exists():
            try:
                store = json.loads(p.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                store = {}
        store[str(self.project_file.resolve())] = file_hash(self.project_file)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(store, indent=2), encoding="utf-8")

    # ---- execution ------------------------------------------------------------
    def fire(self, event: HookEvent, payload: dict[str, Any] | None = None) -> HookOutcome:
        data = redact_obj({"event": event.value, **(payload or {})})
        for h in self.hooks:
            if h.event != event or not h.enabled or h.problems:
                continue
            if h.scope == "project" and h.command and not self.is_project_trusted():
                self.notify(f"[hook skipped] project hook '{h.name}' is untrusted (run 'cloudforge hooks trust')")
                continue
            outcome = self._run(h, event, data)
            if outcome and outcome.blocked and h.blocking_event:
                self.notify(f"[hook blocked] {h.name}: {outcome.message}")
                return outcome
        return HookOutcome()

    def _run(self, h: HookDef, event: HookEvent, data: dict[str, Any]) -> HookOutcome | None:
        fail = HookOutcome(True, "") if h.blocking_event else HookOutcome()
        if h.callback:
            try:
                return h.callback(event, data)
            except Exception as exc:
                fail.message = f"hook '{h.name}' crashed: {exc}"
                self.notify(f"[hook error] {fail.message}")
                return fail
        if not h.command:
            return None
        self.notify(f"[hook] {h.name} ({event.value}): {' '.join(h.command)}")
        exe = shutil.which(h.command[0])
        if not exe:
            fail.message = f"hook '{h.name}': executable not found: {h.command[0]}"
            return fail
        try:
            proc = subprocess.run([exe, *h.command[1:]], input=json.dumps(data, default=str), capture_output=True, text=True,
                                  encoding="utf-8", errors="replace", timeout=h.timeout, cwd=self.workspace)  # fmt: skip
        except subprocess.TimeoutExpired:
            fail.message = f"hook '{h.name}' timed out after {h.timeout}s"
            return fail
        except OSError as exc:
            fail.message = f"hook '{h.name}' failed to start: {exc}"
            return fail
        if proc.returncode != 0:
            msg = redact((proc.stdout + proc.stderr).strip())[:500] or f"exit code {proc.returncode}"
            return HookOutcome(h.blocking_event, f"hook '{h.name}' failed: {msg}")
        return HookOutcome()
