"""Tool package. ``default_registry`` wires built-in tools; add more via ``ToolRegistry.register``."""

from cloudforge.tools.base import (
    PermissionLevel,
    RiskAssessment,
    Tool,
    ToolContext,
    ToolRegistry,
    ToolResult,
)
from cloudforge.tools.workspace import WorkspaceError, resolve_in_workspace


def default_registry() -> ToolRegistry:
    from cloudforge.tools import (
        capability_tools,
        cloud_tools,
        document_tools,
        fs_tools,
        knowledge_tools,
        memory_tools,
        misc_tools,
        plugin_tools,
        terminal,
    )

    reg = ToolRegistry()
    for mod in (fs_tools, misc_tools, terminal, capability_tools, document_tools, plugin_tools, knowledge_tools, memory_tools, cloud_tools):
        mod.register(reg)
    return reg


__all__ = [
    "PermissionLevel", "RiskAssessment", "Tool", "ToolContext", "ToolRegistry", "ToolResult",
    "WorkspaceError", "default_registry", "resolve_in_workspace",
]  # fmt: skip
