"""Secret redaction used for logs, sessions, UI output and tool output."""

from __future__ import annotations

import re
import threading
from typing import Any

REDACTED = "[REDACTED]"

_PATTERNS: list[re.Pattern[str]] = [
    re.compile(r"sk-[A-Za-z0-9_\-]{16,}"),
    re.compile(r"(?i)bearer\s+[A-Za-z0-9._\-]{10,}"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.S),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
]
_KV = re.compile(
    r"""(?ix)
    (?P<key>["']?[\w.\-]*(?:api[_-]?key|secret|token|password|passwd|pwd|authorization)[\w.\-]*["']?)
    (?P<sep>\s*[:=]\s*)
    (?P<val>"[^"\n]{3,}"|'[^'\n]{3,}'|[^\s"',}]{3,})
    """
)

_lock = threading.Lock()
_literals: set[str] = set()


def register_secret(value: str | None) -> None:
    """Remember an exact secret value so it is redacted wherever it appears."""
    if value and len(value) >= 6:
        with _lock:
            _literals.add(value)


def clear_registered_secrets() -> None:
    with _lock:
        _literals.clear()


def redact(text: str) -> str:
    """Return ``text`` with known secret shapes and registered secrets removed."""
    if not text:
        return text
    with _lock:
        literals = sorted(_literals, key=len, reverse=True)
    for lit in literals:
        text = text.replace(lit, REDACTED)
    for pat in _PATTERNS:
        text = pat.sub(REDACTED, text)

    def _kv(m: re.Match[str]) -> str:
        return f"{m.group('key')}{m.group('sep')}{REDACTED}"

    return _KV.sub(_kv, text)


def redact_obj(obj: Any) -> Any:
    """Recursively redact strings inside dicts/lists/tuples."""
    if isinstance(obj, str):
        return redact(obj)
    if isinstance(obj, dict):
        return {k: redact_obj(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [redact_obj(v) for v in obj]
    if isinstance(obj, tuple):
        return tuple(redact_obj(v) for v in obj)
    return obj
