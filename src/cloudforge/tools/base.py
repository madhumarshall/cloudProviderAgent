"""Tool framework: manifest-style Tool objects and a registry."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ValidationError

from cloudforge.config.settings import Settings
from cloudforge.logging.redaction import redact
from cloudforge.providers.base import ToolSpec
from cloudforge.tools.workspace import WorkspaceError


class PermissionLevel(str, Enum):
    READ = "read"
    WRITE = "write"
    EXECUTE = "execute"
    DESTRUCTIVE = "destructive"
    NETWORK = "network"


class ToolResult(BaseModel):
    ok: bool
    summary: str = ""
    data: dict[str, Any] = {}
    error: str | None = None
    truncated: bool = False
    changed_paths: list[str] = []

    def to_observation(self, limit: int = 20_000) -> str:
        text = json.dumps(self.model_dump(exclude_defaults=False), default=str)
        text = redact(text)
        if len(text) > limit:
            text = text[:limit] + f'... [observation truncated at {limit} chars]'
        return text


@dataclass
class ToolContext:
    workspace: Path
    settings: Settings
    extras: dict[str, Any] = field(default_factory=dict)


@dataclass
class RiskAssessment:
    level: str = "low"  # low | medium | high | critical
    reason: str = ""
    deny: bool = False
    force_approval: bool = False  # requires approval even in AUTO mode
    auto_eligible: bool = False  # EXECUTE-class tools may run unprompted in AUTO only if True


@dataclass
class Tool:
    name: str
    description: str
    input_model: type[BaseModel]
    func: Callable[[ToolContext, Any], ToolResult]
    category: str = "general"
    permission: PermissionLevel = PermissionLevel.READ
    path_fields: tuple[str, ...] = ()  # argument names holding workspace paths (checked centrally)
    assess: Callable[[ToolContext, Any], RiskAssessment] | None = None
    describe: Callable[[Any], str] | None = None
    hook_group: str | None = None  # "file_write" | "command"
    raw_schema: dict[str, Any] | None = None  # JSON schema supplied by an external source (MCP); overrides input_model's
    timeout: float | None = None  # per-tool override of settings.tool_timeout_seconds
    preview: Callable[[ToolContext, Any], str] | None = None  # unified diff / dry-run text shown at approval time

    def spec(self) -> ToolSpec:
        schema = dict(self.raw_schema) if self.raw_schema is not None else self.input_model.model_json_schema()
        schema.pop("title", None)
        schema.setdefault("type", "object")
        return ToolSpec(self.name, self.description, schema)

    def validate(self, raw: dict[str, Any]) -> tuple[Any | None, str | None]:
        try:
            return self.input_model.model_validate(raw), None
        except ValidationError as exc:
            errs = "; ".join(f"{'.'.join(map(str, e['loc'])) or 'arguments'}: {e['msg']}" for e in exc.errors())
            return None, f"Invalid arguments for '{self.name}': {errs}"

    def targets(self, args: Any) -> list[str]:
        out: list[str] = []
        for f in self.path_fields:
            v = getattr(args, f, None)
            if isinstance(v, str):
                out.append(v)
        return out

    def describe_action(self, args: Any) -> str:
        if self.describe:
            return self.describe(args)
        return f"{self.name}({', '.join(f'{k}={v!r}' for k, v in args.model_dump().items())})"[:300]

    def risk(self, ctx: ToolContext, args: Any) -> RiskAssessment:
        if self.assess:
            return self.assess(ctx, args)
        level = {"read": "low", "write": "medium"}.get(self.permission.value, "high")
        return RiskAssessment(level=level)

    def run(self, ctx: ToolContext, args: Any) -> ToolResult:
        try:
            return self.func(ctx, args)
        except WorkspaceError as exc:
            return ToolResult(ok=False, error=f"Workspace boundary: {exc}", summary="blocked by workspace boundary")
        except Exception as exc:
            return ToolResult(ok=False, error=f"{type(exc).__name__}: {redact(str(exc))}", summary="tool raised an error")


class ToolRegistry:
    def __init__(self) -> None:
        self._tools: dict[str, Tool] = {}

    def register(self, tool: Tool, replace: bool = False) -> Tool:
        if tool.name in self._tools and not replace:
            raise ValueError(f"Tool '{tool.name}' already registered")
        self._tools[tool.name] = tool
        return tool

    def get(self, name: str) -> Tool | None:
        return self._tools.get(name)

    def unregister_prefix(self, prefix: str) -> None:
        for n in [n for n in self._tools if n.startswith(prefix)]:
            del self._tools[n]

    def names(self) -> list[str]:
        return sorted(self._tools)

    def all(self) -> list[Tool]:
        return [self._tools[n] for n in self.names()]

    def specs(self, allowed: list[str] | None = None, denied: list[str] | None = None) -> list[ToolSpec]:
        denied_set = set(denied or [])
        return [
            t.spec()
            for t in self.all()
            if (not allowed or t.name in allowed) and t.name not in denied_set
        ]
