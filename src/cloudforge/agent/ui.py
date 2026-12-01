"""UI hooks for the agent loop. ``AgentUI`` is a no-op base so the loop never depends on Rich."""

from __future__ import annotations

from cloudforge.policies import ApprovalRequest


class AgentUI:
    supports_stream = False  # True when stream_text/stream_end render incremental model text

    def notice(self, message: str) -> None: ...
    def warn(self, message: str) -> None: ...
    def assistant_text(self, text: str) -> None: ...
    def stream_text(self, delta: str) -> None: ...
    def stream_end(self) -> None: ...
    def tool_call(self, name: str, summary: str) -> None: ...
    def tool_result(self, name: str, ok: bool, summary: str) -> None: ...
    def approve(self, request: ApprovalRequest) -> bool:
        return False  # non-interactive default: deny


class RecordingUI(AgentUI):
    """Collects events; handy for tests and non-interactive callers."""

    def __init__(self, approve_all: bool = False, approvals: list[bool] | None = None):
        self.events: list[tuple[str, str]] = []
        self.requests: list[ApprovalRequest] = []
        self._approve_all = approve_all
        self._approvals = list(approvals or [])

    def notice(self, message: str) -> None:
        self.events.append(("notice", message))

    def warn(self, message: str) -> None:
        self.events.append(("warn", message))

    def assistant_text(self, text: str) -> None:
        self.events.append(("text", text))

    def tool_call(self, name: str, summary: str) -> None:
        self.events.append(("tool_call", f"{name}: {summary}"))

    def tool_result(self, name: str, ok: bool, summary: str) -> None:
        self.events.append(("tool_result", f"{name}: {'ok' if ok else 'FAIL'} {summary}"))

    def approve(self, request: ApprovalRequest) -> bool:
        self.requests.append(request)
        if self._approvals:
            return self._approvals.pop(0)
        return self._approve_all
