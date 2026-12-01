"""Central policy enforcement. Every tool call passes through ``PolicyEngine.evaluate``.

The model, skills and tools cannot approve anything: approvals come only from the
``Approver`` callable supplied by the host application (the CLI prompt).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any

from cloudforge.config.settings import Mode, Settings
from cloudforge.tools.base import PermissionLevel, Tool, ToolContext
from cloudforge.tools.workspace import WorkspaceError, resolve_in_workspace


class Action(str, Enum):
    ALLOW = "allow"
    ASK = "ask"
    DENY = "deny"


@dataclass
class PolicyDecision:
    action: Action
    risk: str
    reason: str
    description: str
    targets: list[str] = field(default_factory=list)


@dataclass
class ApprovalRequest:
    tool: str
    description: str
    targets: list[str]
    reason: str
    risk: str
    preview: str = ""  # optional diff / dry-run text for the approval prompt

Approver = Callable[[ApprovalRequest], bool]


def deny_all(_: ApprovalRequest) -> bool:
    """Default approver for non-interactive use: nothing needing approval is ever approved."""
    return False


class PolicyEngine:
    def __init__(self, settings: Settings, workspace: Path, mode: Mode | None = None):
        self.settings = settings
        self.workspace = workspace.resolve()
        self.mode = mode or settings.mode

    def evaluate(self, tool: Tool, args: Any, extras: dict[str, Any] | None = None) -> PolicyDecision:
        s = self.settings
        desc = tool.describe_action(args)
        targets = tool.targets(args)

        def decide(action: Action, risk: str, reason: str) -> PolicyDecision:
            return PolicyDecision(action, risk, reason, desc, targets)

        if tool.name in s.denied_tools:
            return decide(Action.DENY, "high", f"tool '{tool.name}' is in denied_tools")
        if s.allowed_tools and tool.name not in s.allowed_tools:
            return decide(Action.DENY, "high", f"tool '{tool.name}' is not in allowed_tools")
        for t in targets:
            try:
                resolve_in_workspace(self.workspace, t)
            except WorkspaceError as exc:
                return decide(Action.DENY, "critical", f"workspace boundary: {exc}")

        risk = tool.risk(ToolContext(self.workspace, s, extras or {}), args)
        if risk.deny:
            return decide(Action.DENY, risk.level, risk.reason or "blocked by tool risk assessment")

        read_only = tool.permission == PermissionLevel.READ
        if read_only and not risk.force_approval:
            return decide(Action.ALLOW, risk.level, "read-only")

        if self.mode == Mode.PLAN:
            return decide(Action.DENY, risk.level, "PLAN mode: side-effecting or sensitive actions are not executed")

        if self.mode == Mode.ASK or risk.force_approval:
            return decide(Action.ASK, risk.level, risk.reason or f"{tool.permission.value} action requires approval")

        # AUTO: only inside explicit boundaries
        if tool.permission == PermissionLevel.DESTRUCTIVE:
            return decide(Action.ASK, risk.level, "destructive actions always need approval")
        if tool.permission == PermissionLevel.NETWORK:
            return decide(Action.ASK, risk.level, "network actions always need approval")
        if tool.permission.value in s.auto_allowed_permissions or risk.auto_eligible:
            return decide(Action.ALLOW, risk.level, "AUTO mode within configured boundaries")
        return decide(Action.ASK, risk.level, "not covered by AUTO allow-list")

    @staticmethod
    def request_for(tool: Tool, decision: PolicyDecision, preview: str = "") -> ApprovalRequest:
        return ApprovalRequest(tool.name, decision.description, decision.targets, decision.reason, decision.risk, preview)
