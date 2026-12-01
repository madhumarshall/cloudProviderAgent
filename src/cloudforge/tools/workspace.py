"""Workspace boundary enforcement."""

from __future__ import annotations

import fnmatch
from pathlib import Path


class WorkspaceError(Exception):
    """Raised when a path escapes the configured workspace."""


def resolve_in_workspace(root: Path, raw: str) -> Path:
    """Resolve ``raw`` (relative or absolute) and require it to live inside ``root``.

    Symlinks and ``..`` segments are resolved first, so they cannot be used to escape.
    """
    if raw is None or "\x00" in raw:
        raise WorkspaceError("invalid path")
    root = root.resolve()
    p = Path(raw).expanduser()
    candidate = p if p.is_absolute() else root / p
    resolved = candidate.resolve(strict=False)
    try:
        resolved.relative_to(root)
    except ValueError:
        raise WorkspaceError(f"'{raw}' resolves outside the workspace ({root})") from None
    return resolved


def rel(root: Path, p: Path) -> str:
    try:
        return p.resolve().relative_to(root.resolve()).as_posix() or "."
    except ValueError:
        return str(p)


SENSITIVE_PATTERNS = (".env", ".env.*", "*.pem", "*.key", "id_rsa*", "id_ed25519*", "*.pfx", "*.p12", "credentials*", "*.kdbx")


def is_sensitive(path: Path) -> bool:
    name = path.name.lower()
    return any(fnmatch.fnmatch(name, pat) for pat in SENSITIVE_PATTERNS)


SKIP_DIRS = {".git", ".venv", "venv", "node_modules", "__pycache__", ".idea", ".gradle", "target", "build", "dist", ".pytest_cache", ".ruff_cache"}
