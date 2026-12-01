"""Session persistence with secret redaction."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from cloudforge.config.settings import home_dir
from cloudforge.logging.redaction import redact_obj


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


class Session(BaseModel):
    id: str
    title: str = ""
    created_at: str = Field(default_factory=_now)
    updated_at: str = Field(default_factory=_now)
    workspace: str = ""
    provider: str = ""
    model: str = ""
    runs: int = 0
    messages: list[dict[str, Any]] = []
    usage: dict[str, int] = Field(default_factory=lambda: {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0, "cached_tokens": 0})


def history_chars(messages: list[dict[str, Any]]) -> int:
    return sum(len(json.dumps(m, default=str)) for m in messages)


def shrink_tool_outputs(messages: list[dict[str, Any]], max_len: int = 300) -> tuple[list[dict[str, Any]], int]:
    """Free local compaction: cut long tool results in all but the latest turn. Returns (messages, chars_saved)."""
    last_user = max((i for i, m in enumerate(messages) if m.get("role") == "user"), default=0)
    saved, out = 0, []
    for i, m in enumerate(messages):
        c = m.get("content")
        if i < last_user and m.get("role") == "tool" and isinstance(c, str) and len(c) > max_len:
            saved += len(c) - max_len
            m = {**m, "content": c[:max_len] + f"\n[...{len(c) - max_len} chars trimmed to save context]"}
        out.append(m)
    return out, saved


def compact_messages(messages: list[dict[str, Any]], max_chars: int) -> tuple[list[dict[str, Any]], int]:
    """Drop the oldest whole turns (user message onward) until under ``max_chars``.

    Always keeps the most recent turn so tool-call/observation pairs stay intact.
    Returns ``(messages, dropped_messages)``.
    """

    def size(ms: list[dict[str, Any]]) -> int:
        return sum(len(json.dumps(m, default=str)) for m in ms)

    starts = [i for i, m in enumerate(messages) if m.get("role") == "user"]
    dropped = 0
    cur = messages
    while size(cur) > max_chars and len(starts) > 1:
        cut = starts[1] - starts[0]
        dropped += cut
        cur = cur[cut:]
        starts = [s - cut for s in starts[1:]]
    return cur, dropped


class SessionStore:
    def __init__(self, root: Path | None = None):
        self.root = root or home_dir() / "sessions"

    def _path(self, sid: str) -> Path:
        if not sid.replace("-", "").isalnum():
            raise ValueError("invalid session id")
        return self.root / f"{sid}.json"

    def create(self, workspace: str = "", provider: str = "", model: str = "") -> Session:
        s = Session(id=uuid.uuid4().hex[:12], workspace=workspace, provider=provider, model=model)
        self.save(s)
        self.set_current(s.id)
        return s

    def save(self, s: Session) -> None:
        s.updated_at = _now()
        self.root.mkdir(parents=True, exist_ok=True)
        self._path(s.id).write_text(json.dumps(redact_obj(s.model_dump()), indent=1, default=str), encoding="utf-8")

    def load(self, sid: str) -> Session:
        p = self._path(sid)
        if not p.exists():
            raise FileNotFoundError(f"No such session: {sid}")
        return Session.model_validate_json(p.read_text(encoding="utf-8"))

    def list(self) -> list[Session]:
        out: list[Session] = []
        for p in self.root.glob("*.json") if self.root.exists() else []:
            if p.name == "current.json":
                continue
            try:
                out.append(Session.model_validate_json(p.read_text(encoding="utf-8")))
            except Exception:
                continue
        return sorted(out, key=lambda s: s.updated_at, reverse=True)

    def set_current(self, sid: str) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        (self.root / "current.json").write_text(json.dumps({"id": sid}), encoding="utf-8")

    def current(self) -> Session | None:
        p = self.root / "current.json"
        if not p.exists():
            return None
        try:
            return self.load(json.loads(p.read_text(encoding="utf-8"))["id"])
        except Exception:
            return None
