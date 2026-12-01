"""Capability tools: let the model discover and enable MCP servers. Credentials are collected from the *user* only."""

from __future__ import annotations

from pydantic import BaseModel, Field

from cloudforge.mcp.client import McpError
from cloudforge.mcp.registry import search_registry
from cloudforge.tools.base import PermissionLevel, RiskAssessment, Tool, ToolContext, ToolRegistry, ToolResult


class FindArgs(BaseModel):
    query: str = Field(description="Keywords for the capability needed, e.g. 'mysql', 'excel', 'postgres database'.")


class RegistrySearchArgs(BaseModel):
    query: str = Field(description="Search text for the public MCP registry, e.g. 'snowflake'.")


class EnableArgs(BaseModel):
    server_id: str = Field(description="Id from find_capabilities or search_mcp_registry.")
    reason: str = Field(description="Why this capability is needed for the user's goal.")


def find_capabilities(ctx: ToolContext, a: FindArgs) -> ToolResult:
    mgr = ctx.extras.get("mcp")
    if mgr is None:
        return ToolResult(ok=False, error="MCP support is not available in this run.")
    rows = mgr.find(a.query)
    return ToolResult(ok=True, summary=f"{len(rows)} capability match(es)", data={"matches": rows})


def search_mcp_registry(ctx: ToolContext, a: RegistrySearchArgs) -> ToolResult:
    try:
        found = search_registry(a.query)
    except ConnectionError as exc:
        return ToolResult(ok=False, error=str(exc))
    ctx.extras.setdefault("registry_results", {}).update({s.id: s for s in found})
    rows = [{"id": s.id, "description": s.description[:120], "runs": f"{s.command} {' '.join(s.args)}" if s.transport == "stdio" else s.url,
             "needs": [f.name for f in s.fields]} for s in found]  # fmt: skip
    return ToolResult(ok=True, summary=f"{len(rows)} registry result(s)", data={"results": rows})


def _enable_assess(ctx: ToolContext, a: EnableArgs) -> RiskAssessment:
    return RiskAssessment("medium", "starts an external MCP server and asks you for its connection details", force_approval=True)


def enable_capability(ctx: ToolContext, a: EnableArgs) -> ToolResult:
    mgr, prompter = ctx.extras.get("mcp"), ctx.extras.get("prompter")
    if mgr is None or prompter is None:
        return ToolResult(ok=False, error="Interactive configuration is unavailable here. Ask the user to run 'cloudforge mcp add <id>'.")
    server = mgr.get(a.server_id)
    if server is None:
        found = ctx.extras.get("registry_results", {}).get(a.server_id)
        try:
            server = mgr.add(found) if found else mgr.add_catalog(a.server_id)
        except (KeyError, ValueError) as exc:
            return ToolResult(ok=False, error=str(exc))
    ok, msg = mgr.configure(server, prompter)
    if not ok:
        return ToolResult(ok=False, error=f"Configuration not completed: {msg}", summary="user did not provide connection details")
    try:
        names = mgr.connect(server.id)
    except McpError as exc:
        return ToolResult(ok=False, error=str(exc), summary="could not start MCP server")
    return ToolResult(ok=True, summary=f"'{server.id}' enabled with {len(names)} tool(s)", data={"tools": names})


def register(reg: ToolRegistry) -> None:
    reg.register(Tool("find_capabilities", "Find configured MCP servers and installable catalog entries matching a need (database, excel, ...). Local, cheap.", FindArgs, find_capabilities, "meta", PermissionLevel.READ))
    reg.register(Tool("search_mcp_registry", "Search the public MCP registry for a server when the catalog has no match.", RegistrySearchArgs, search_mcp_registry, "meta", PermissionLevel.NETWORK,
                      describe=lambda a: f"search the MCP registry for '{a.query}'"))  # fmt: skip
    reg.register(Tool("enable_capability", "Set up and start an MCP server. The USER is asked for hosts/passwords; never ask for them in chat. New tools appear on your next step.", EnableArgs, enable_capability, "meta", PermissionLevel.EXECUTE,
                      assess=_enable_assess, describe=lambda a: f"enable MCP server '{a.server_id}' ({a.reason[:80]})", timeout=900))  # fmt: skip
