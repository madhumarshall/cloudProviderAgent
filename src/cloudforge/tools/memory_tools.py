"""Memory tools: the agent can save a short fact/preference for future sessions (with approval) or forget one."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from cloudforge.memory import MemoryStore
from cloudforge.tools.base import PermissionLevel, RiskAssessment, Tool, ToolContext, ToolRegistry, ToolResult


class RememberArgs(BaseModel):
    text: str = Field(description="One short fact or preference worth keeping across sessions (max ~400 chars). Never include secrets.")
    scope: Literal["workspace", "global"] = Field("workspace", description="'workspace' = only this project folder; 'global' = everywhere.")


def _remember_assess(ctx: ToolContext, a: RememberArgs) -> RiskAssessment:
    return RiskAssessment("low", "saves a note to your local long-term memory (~/.cloudforge/memory.json)", force_approval=True)


def remember(ctx: ToolContext, a: RememberArgs) -> ToolResult:
    entry = (ctx.extras.get("memory") or MemoryStore()).add(a.text, ctx.workspace, a.scope)
    return ToolResult(ok=True, summary=f"remembered [{entry['id']}] ({'global' if entry['scope'] == 'global' else 'this workspace'})", data={"id": entry["id"]})


class ForgetArgs(BaseModel):
    id: str = Field(description="Memory id shown in the 'Saved memory' list.")


def _forget_assess(ctx: ToolContext, a: ForgetArgs) -> RiskAssessment:
    return RiskAssessment("low", "removes a saved memory", force_approval=True)


def forget(ctx: ToolContext, a: ForgetArgs) -> ToolResult:
    n = (ctx.extras.get("memory") or MemoryStore()).forget(a.id)
    return ToolResult(ok=n > 0, summary=f"forgot {n} memory item(s)" if n else "", error=None if n else f"No memory with id {a.id}")


def register(reg: ToolRegistry) -> None:
    reg.register(Tool("remember", "Save a short fact or preference to long-term memory so future sessions know it (only when the user asks you to remember something). Needs approval.",
                      RememberArgs, remember, "memory", PermissionLevel.WRITE, assess=_remember_assess,
                      describe=lambda a: f"remember ({a.scope}): {a.text[:100]}"))  # fmt: skip
    reg.register(Tool("forget", "Remove an item from long-term memory by id.", ForgetArgs, forget, "memory", PermissionLevel.WRITE,
                      assess=_forget_assess, describe=lambda a: f"forget memory {a.id}"))  # fmt: skip
