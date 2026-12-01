"""Persistent MCP server configuration (``~/.cloudforge/mcp.json``). Holds no secret values - only env var *names*."""

from __future__ import annotations

import json
from pathlib import Path

from pydantic import BaseModel, Field, ValidationError

from cloudforge.config.settings import home_dir


class FieldSpec(BaseModel):
    name: str
    label: str = ""
    secret: bool = False
    required: bool = True
    default: str = ""


class ServerConfig(BaseModel):
    id: str
    name: str = ""
    description: str = ""
    transport: str = "stdio"  # stdio | http
    command: str = ""
    args: list[str] = Field(default_factory=list)  # ${VAR} expanded from the environment at launch
    fields: list[FieldSpec] = Field(default_factory=list)  # env vars supplied by the user
    fixed_env: dict[str, str] = Field(default_factory=dict)  # non-secret constants passed to the server
    url: str = ""
    header_envs: dict[str, str] = Field(default_factory=dict)  # HTTP header name -> env var holding its value
    keywords: list[str] = Field(default_factory=list)
    enabled: bool = True
    source: str = "custom"  # catalog | registry | custom
    trust_read_hints: bool = False  # honour the server's readOnlyHint (then read-only tools skip approval)
    notes: str = ""


class McpConfig(BaseModel):
    servers: dict[str, ServerConfig] = Field(default_factory=dict)


def config_path() -> Path:
    return home_dir() / "mcp.json"


def load_config(path: Path | None = None) -> McpConfig:
    p = path or config_path()
    if not p.exists():
        return McpConfig()
    try:
        return McpConfig.model_validate(json.loads(p.read_text(encoding="utf-8")))
    except (ValueError, ValidationError) as exc:
        raise ValueError(f"Invalid MCP config {p}: {exc}") from exc


def save_config(cfg: McpConfig, path: Path | None = None) -> Path:
    p = path or config_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(cfg.model_dump_json(indent=2), encoding="utf-8")
    return p
