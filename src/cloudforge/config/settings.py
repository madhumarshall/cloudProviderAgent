"""Non-secret user settings, stored separately from credentials."""

from __future__ import annotations

import json
import os
import re
from enum import Enum
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field, ValidationError


class Mode(str, Enum):
    ASK = "ask"
    PLAN = "plan"
    AUTO = "auto"


DEFAULT_COMMAND_ALLOWLIST = [
    "pytest", "python -m pytest", "ruff", "mypy", "git status", "git diff", "git log",
    "mvn test", "mvnw test", "gradle test", "gradlew test", "npm test", "go test",
    "cargo test", "dotnet test",
]  # fmt: skip


class Settings(BaseModel):
    """Preferences only. API keys are NEVER stored here."""

    provider: str = "openai"
    base_url: str | None = None
    model: str | None = None
    fallback_model: str | None = None  # only used if explicitly configured; always disclosed
    mode: Mode = Mode.ASK
    workspace: str | None = None

    max_iterations: int = Field(20, ge=1, le=500)
    run_timeout_seconds: int = Field(600, ge=5)
    tool_timeout_seconds: int = Field(120, ge=1)
    command_timeout_seconds: int = Field(60, ge=1)
    output_limit_chars: int = Field(20_000, ge=500)
    max_total_tokens: int | None = Field(None, ge=1)  # optional per-run usage budget
    max_repeated_failures: int = Field(3, ge=1)
    context_char_limit: int = Field(300_000, ge=10_000)
    stop_on_denial: bool = True
    stream: bool = True  # stream model text as it is generated (only where the provider supports it)
    memory_enabled: bool = True  # inject saved long-term memories into the system prompt
    project_instructions: bool = True  # read AGENTS.md / CLOUDFORGE.md from the workspace

    temperature: float | None = None
    reasoning_effort: str | None = None
    verbosity: str | None = None
    embedding_model: str | None = None  # enables vector search in the knowledge base (embedding calls may cost money)
    auto_allowed_permissions: list[str] = Field(default_factory=lambda: ["read", "write"])
    allowed_tools: list[str] = Field(default_factory=list)  # empty = all registered
    denied_tools: list[str] = Field(default_factory=list)
    command_allowlist: list[str] = Field(default_factory=lambda: list(DEFAULT_COMMAND_ALLOWLIST))
    command_denylist: list[str] = Field(default_factory=list)  # extra regex patterns

    disabled_skills: list[str] = Field(default_factory=list)
    disabled_hooks: list[str] = Field(default_factory=list)
    max_selected_skills: int = Field(4, ge=0, le=10)

    # Cloud context (non-secret). Credentials always come from the cloud CLIs' own stores (SSO cache, ~/.aws, az, gcloud).
    clouds: list[str] = Field(default_factory=list)  # clouds you work with: aws | azure | gcp (empty = all)
    default_cloud: str | None = None  # used to pick skills when a goal does not name a cloud
    aws_profile: str | None = None
    aws_region: str | None = None
    azure_subscription: str | None = None
    gcp_project: str | None = None
    cloud_readonly_auto: bool = True  # read-only cloud CLI calls (list/describe/get/show) run without asking; changes always ask
    verbose: bool = False
    setup_complete: bool = False


def home_dir() -> Path:
    env = os.environ.get("CLOUDFORGE_HOME")
    return Path(env).expanduser() if env else Path.home() / ".cloudforge"


def config_path() -> Path:
    return home_dir() / "config.json"


class ConfigError(Exception):
    pass


def load_settings(path: Path | None = None) -> Settings:
    path = path or config_path()
    if not path.exists():
        return Settings()
    try:
        data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
        return Settings.model_validate(data)
    except (json.JSONDecodeError, ValidationError, OSError) as exc:
        raise ConfigError(f"Invalid config file {path}: {exc}. Fix it or run 'cloudforge setup'.") from exc


def save_settings(settings: Settings, path: Path | None = None) -> Path:
    path = path or config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(settings.model_dump_json(indent=2, exclude_none=False), encoding="utf-8")
    return path


def resolve_workspace(settings: Settings, override: str | Path | None = None) -> Path:
    raw = override or settings.workspace or Path.cwd()
    return Path(normalize_user_path(str(raw))).expanduser().resolve()


def normalize_user_path(raw: str) -> str:
    """Accept Git Bash / MSYS style paths (/c/Users/x, /mnt/c/x) on Windows and return a native path."""
    raw = raw.strip().strip('"').strip("'")
    if os.name == "nt":
        m = re.match(r"^/(?:mnt/)?([a-zA-Z])(?:/(.*))?$", raw)
        if m:
            return f"{m.group(1).upper()}:\\" + (m.group(2) or "").replace("/", "\\")
    return raw
