"""MCP server lifecycle: configure (credentials via env vars) -> connect -> expose tools in the ToolRegistry."""

from __future__ import annotations

import logging
import os
import re
import shutil
from collections.abc import Callable
from typing import Any

from pydantic import BaseModel, ConfigDict

from cloudforge.config import credentials
from cloudforge.logging.redaction import register_secret
from cloudforge.mcp.catalog import CATALOG, CatalogEntry, _words, match_intent, search_catalog
from cloudforge.mcp.client import HttpMcpClient, McpError, StdioMcpClient, _BaseClient
from cloudforge.mcp.store import FieldSpec, ServerConfig, load_config, save_config
from cloudforge.tools.base import PermissionLevel, RiskAssessment, Tool, ToolContext, ToolRegistry, ToolResult

log = logging.getLogger("cloudforge.mcp")
TOOL_PREFIX = "mcp_"
_VAR = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")
RUNNER_HELP = {
    "npx": "Node.js (npx) is not installed or not on PATH. Install Node.js LTS from https://nodejs.org and reopen the terminal.",
    "uvx": "'uvx' (the uv tool runner) is not installed. Install it with:  pip install uv   (or https://docs.astral.sh/uv/)",
}


class McpArgs(BaseModel):
    """Arguments for an MCP tool; validated by the MCP server against its own schema."""

    model_config = ConfigDict(extra="allow")


class Prompter:  # structural type of cloudforge.setup_wizard.Prompter, kept local to avoid an import cycle
    def say(self, message: str) -> None: ...
    def secret(self, message: str) -> str: ...
    def confirm(self, message: str, default: bool = False) -> bool: ...
    def text(self, message: str, default: str = "") -> str: ...


def entry_to_config(e: CatalogEntry) -> ServerConfig:
    return ServerConfig(
        id=e.id, name=e.name, description=e.description, command=e.runner,
        args=(["-y"] if e.runner == "npx" else []) + [e.package, *e.args],
        fields=[FieldSpec(name=f.name, label=f.label, secret=f.secret, required=f.required, default=f.default) for f in e.fields],
        fixed_env=dict(e.fixed_env), keywords=list(e.keywords), source="catalog", trust_read_hints=True, notes=e.notes,
    )  # fmt: skip


def _safe(text: str) -> str:
    return re.sub(r"[^a-zA-Z0-9_]+", "_", text).strip("_")


def result_to_tool_result(res: dict[str, Any], limit: int) -> ToolResult:
    parts = [c.get("text", "") for c in res.get("content", []) if c.get("type") == "text"]
    others = [c.get("type", "?") for c in res.get("content", []) if c.get("type") != "text"]
    text = "\n".join(p for p in parts if p)
    if res.get("structuredContent") and not text:
        text = str(res["structuredContent"])
    if others:
        text += f"\n[non-text content omitted: {', '.join(others)}]"
    truncated = len(text) > limit
    text = text[:limit]
    if res.get("isError"):
        return ToolResult(ok=False, error=text or "MCP tool reported an error", summary=text[:120] or "tool error")
    return ToolResult(ok=True, summary=(text.splitlines() or [""])[0][:120], data={"content": text}, truncated=truncated)


class McpManager:
    def __init__(self, registry: ToolRegistry, notify: Callable[[str], None] | None = None):
        self.registry = registry
        self.notify = notify or (lambda _m: None)
        self._clients: dict[str, _BaseClient] = {}
        self._tool_names: dict[str, list[str]] = {}
        self._errors: dict[str, str] = {}
        self.declined: set[str] = set()

    # ------------------------------------------------------------- config
    def servers(self) -> dict[str, ServerConfig]:
        return load_config().servers

    def get(self, server_id: str) -> ServerConfig | None:
        return self.servers().get(server_id)

    def add(self, server: ServerConfig, replace: bool = False) -> ServerConfig:
        cfg = load_config()
        if server.id in cfg.servers and not replace:
            raise ValueError(f"MCP server '{server.id}' already exists.")
        cfg.servers[server.id] = server
        save_config(cfg)
        return server

    def add_catalog(self, entry_id: str) -> ServerConfig:
        if entry_id not in CATALOG:
            raise KeyError(f"'{entry_id}' is not in the catalog. Try 'cloudforge mcp search <text>'.")
        return self.get(entry_id) or self.add(entry_to_config(CATALOG[entry_id]))

    def remove(self, server_id: str) -> bool:
        self.disconnect(server_id)
        cfg = load_config()
        existed = cfg.servers.pop(server_id, None) is not None
        save_config(cfg)
        return existed

    def set_enabled(self, server_id: str, enabled: bool) -> None:
        cfg = load_config()
        if server_id not in cfg.servers:
            raise KeyError(f"Unknown MCP server '{server_id}'.")
        cfg.servers[server_id].enabled = enabled
        save_config(cfg)
        if not enabled:
            self.disconnect(server_id)

    # ------------------------------------------------------- credentials
    @staticmethod
    def missing_fields(server: ServerConfig) -> list[FieldSpec]:
        return [f for f in server.fields if f.required and not f.default and not credentials.read_env_var(f.name)]

    def configure(self, server: ServerConfig, prompter: Prompter, reconfigure: bool = False) -> tuple[bool, str]:
        """Ask the *user* (never the model) for each missing value and store it as an environment variable."""
        todo = list(server.fields) if reconfigure else self.missing_fields(server)
        for f in server.fields:
            if f not in todo and credentials.read_env_var(f.name):
                prompter.say(f"{f.name}: found in your environment - using it.")
        if not todo:
            return True, "all values already available in the environment"
        persist = False
        if credentials.user_env_supported():
            prompter.say("Values are stored as environment variables (not in project files, sessions or logs).")
            persist = prompter.confirm("Save them as Windows user environment variables so they persist for new terminals? (No = this session only)", True)
        else:
            prompter.say("Values are kept for this session only. To persist them, add 'export NAME=value' lines to your shell profile.")
        for f in todo:
            hint = f" (default {f.default})" if f.default and not f.secret else ""
            value = ""
            for _ in range(2):
                value = (prompter.secret(f"{f.label} [{f.name}]") if f.secret else prompter.text(f"{f.label} [{f.name}]{hint}", f.default)).strip()
                if value or not f.required:
                    break
                prompter.say("A value is required.")
            if not value:
                if f.required:
                    return False, f"no value given for {f.name}"
                continue
            os.environ[f.name] = value
            if f.secret:
                register_secret(value)
            if persist:
                credentials.store_user_env_var(f.name, value)
        return True, "configured"

    def _env_for(self, server: ServerConfig) -> dict[str, str]:
        env = dict(server.fixed_env)
        for f in server.fields:
            val = credentials.read_env_var(f.name) or f.default
            if not val:
                if f.required:
                    raise McpError(f"Missing environment variable {f.name} ({f.label}). Run 'cloudforge mcp configure {server.id}'.")
                continue
            env[f.name] = val
            if f.secret:
                register_secret(val)
        return env

    @staticmethod
    def _expand(text: str, env: dict[str, str]) -> str:
        return _VAR.sub(lambda m: env.get(m.group(1)) or credentials.read_env_var(m.group(1)) or "", text)

    # --------------------------------------------------------- lifecycle
    def is_connected(self, server_id: str) -> bool:
        return server_id in self._clients

    def status(self, server: ServerConfig) -> str:
        if server.id in self._clients:
            return f"connected ({len(self._tool_names.get(server.id, []))} tools)"
        if not server.enabled:
            return "disabled"
        if server.id in self._errors:
            return f"error: {self._errors[server.id][:80]}"
        if self.missing_fields(server):
            return "needs configuration"
        return "ready (starts when needed)"

    def connect(self, server_id: str, timeout: float = 90) -> list[str]:
        server = self.get(server_id)
        if server is None:
            raise McpError(f"Unknown MCP server '{server_id}'.")
        if not server.enabled:
            raise McpError(f"MCP server '{server_id}' is disabled (cloudforge mcp enable {server_id}).")
        if server_id in self._clients:
            return self._tool_names.get(server_id, [])
        env = self._env_for(server)
        client: _BaseClient
        if server.transport == "http":
            headers = {h: self._expand("${" + v + "}", env) for h, v in server.header_envs.items()}
            client = HttpMcpClient(server.url, headers)
        else:
            if not shutil.which(server.command):
                raise McpError(RUNNER_HELP.get(server.command, f"Command '{server.command}' not found on PATH."))
            self.notify(f"Starting MCP server '{server_id}' (first run may download the package; this can take a minute)...")
            client = StdioMcpClient(server.command, [self._expand(a, env) for a in server.args], env)
        try:
            client.start(timeout)
            tools = client.list_tools(30)
        except McpError as exc:
            client.close()
            self._errors[server_id] = str(exc)
            raise
        self._errors.pop(server_id, None)
        self._clients[server_id] = client
        self._tool_names[server_id] = self._register(server, tools)
        self.notify(f"MCP server '{server_id}' connected: {len(tools)} tool(s).")
        return self._tool_names[server_id]

    def disconnect(self, server_id: str) -> None:
        client = self._clients.pop(server_id, None)
        if client:
            client.close()
        self.registry.unregister_prefix(f"{TOOL_PREFIX}{_safe(server_id)}__")
        self._tool_names.pop(server_id, None)

    def close_all(self) -> None:
        for sid in list(self._clients):
            self.disconnect(sid)

    def _register(self, server: ServerConfig, tools: list[dict[str, Any]]) -> list[str]:
        names = []
        for t in tools:
            tname = t.get("name")
            if not tname:
                continue
            full = f"{TOOL_PREFIX}{_safe(server.id)}__{_safe(tname)}"[:64]
            ann = t.get("annotations") or {}
            read_only = bool(ann.get("readOnlyHint")) and server.trust_read_hints
            schema = t.get("inputSchema") or {"type": "object", "properties": {}}
            schema.setdefault("type", "object")
            desc = f"[{server.id}] {(t.get('description') or tname).strip()}"[:400]
            self.registry.register(Tool(
                name=full, description=desc, input_model=McpArgs, func=self._make_func(server.id, tname), category=f"mcp:{server.id}",
                permission=PermissionLevel.READ if read_only else PermissionLevel.NETWORK,
                assess=lambda ctx, a, sid=server.id, ro=read_only: RiskAssessment(
                    "low" if ro else "medium", f"calls external MCP server '{sid}'" + ("" if ro else " (may change data)")),
                describe=lambda a, sid=server.id, tn=tname: f"{sid}.{tn}({_short(a.model_dump())})",
                raw_schema=schema, timeout=120,
            ), replace=True)  # fmt: skip
            names.append(full)
        return names

    def _make_func(self, server_id: str, tool_name: str) -> Callable[[ToolContext, Any], ToolResult]:
        def run(ctx: ToolContext, args: Any) -> ToolResult:
            client = self._clients.get(server_id)
            if client is None:
                return ToolResult(ok=False, error=f"MCP server '{server_id}' is not connected.")
            try:
                res = client.call_tool(tool_name, args.model_dump(), timeout=110)
            except McpError as exc:
                return ToolResult(ok=False, error=str(exc), summary="MCP call failed")
            return result_to_tool_result(res, ctx.settings.output_limit_chars)

        return run

    # --------------------------------------------------- dynamic selection
    def prepare(self, goal: str) -> list[str]:
        """Connect enabled, fully-configured servers whose keywords appear in the goal. Local and free (no model call)."""
        words = _words(goal)
        started = []
        for sid, s in self.servers().items():
            if not s.enabled or sid in self._clients or sid in self._errors:
                continue
            if words & (set(s.keywords) | _words(f"{s.id} {s.name}")) and not self.missing_fields(s):
                try:
                    self.connect(sid)
                    started.append(sid)
                except McpError as exc:
                    self.notify(f"Could not start MCP server '{sid}': {exc}")
        return started

    def suggest(self, goal: str) -> tuple[str, list[CatalogEntry]]:
        """Catalog entries the goal seems to need that the user has not set up (or declined this session)."""
        reason, entries = match_intent(goal)
        have = {sid for sid, s in self.servers().items() if s.enabled}
        group_has = {CATALOG[i].group for i in have if i in CATALOG}
        out = [e for e in entries if e.id not in have and e.id not in self.declined]
        if len(entries) > 1 and entries[0].group in group_has:  # generic mention and the user already has one of that kind
            return "", []
        return reason, out

    def find(self, query: str, limit: int = 8) -> list[dict[str, Any]]:
        """Compact, token-cheap capability listing used by the find_capabilities tool."""
        q = _words(query)
        rows: list[dict[str, Any]] = []
        for sid, s in self.servers().items():
            hay = _words(f"{s.id} {s.name} {s.description} {' '.join(s.keywords)}")
            if not q or q & hay:
                rows.append({"id": sid, "kind": "configured", "status": self.status(s), "description": s.description[:120],
                             "tools": self._tool_names.get(sid, [])[:12]})  # fmt: skip
        have = {r["id"] for r in rows}
        for e in search_catalog(query):
            if e.id not in have:
                rows.append({"id": e.id, "kind": "catalog (not set up)", "description": e.description,
                             "needs": [f.name for f in e.fields], "notes": e.notes[:120]})  # fmt: skip
        return rows[:limit]


def _short(d: dict[str, Any], limit: int = 160) -> str:
    text = ", ".join(f"{k}={v!r}" for k, v in d.items())
    return text if len(text) <= limit else text[: limit - 3] + "..."
