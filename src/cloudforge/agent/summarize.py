"""Optional AI summary of older conversation turns (costs one model call; the free local /compact does not)."""

from __future__ import annotations

from typing import Any

from cloudforge.logging.redaction import redact
from cloudforge.providers.base import ModelProvider, Usage

SUMMARY_PROMPT = (
    "Summarize the conversation so far so a coding agent can continue seamlessly. Keep: the user's goals, decisions, "
    "files created/changed (paths), commands run and their outcomes, errors and fixes, open problems and next steps. "
    "Be concise (under 400 words). Do not include secrets."
)
MAX_TRANSCRIPT_CHARS = 60_000


def _transcript(messages: list[dict[str, Any]]) -> str:
    lines: list[str] = []
    for m in messages:
        role, content = m.get("role"), str(m.get("content") or "")
        if role == "tool":
            lines.append(f"[tool {m.get('name', '')}] {content[:300]}")
        elif role == "assistant" and m.get("tool_calls"):
            calls = ", ".join(f"{c['name']}({c['arguments'][:120]})" for c in m["tool_calls"])
            lines.append(f"assistant: {content[:800]} [calls: {calls}]")
        else:
            lines.append(f"{role}: {content[:1500]}")
    text = redact("\n".join(lines))
    return text[-MAX_TRANSCRIPT_CHARS:]


def summarize_history(provider: ModelProvider, model: str, messages: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], Usage] | None:
    """Replace everything before the latest user turn with one summary message. None if there is too little to summarize."""
    last_user = max((i for i, m in enumerate(messages) if m.get("role") == "user"), default=0)
    old, recent = messages[:last_user], messages[last_user:]
    if len(old) < 4:
        return None
    resp = provider.generate(
        [{"role": "system", "content": SUMMARY_PROMPT}, {"role": "user", "content": _transcript(old)}], [], model, {},
    )
    if not resp.text.strip():
        return None
    summary = [{"role": "user", "content": "[Summary of the earlier conversation]\n" + resp.text.strip()},
               {"role": "assistant", "content": "Understood. I will continue from this summary."}]  # fmt: skip
    return summary + recent, resp.usage
