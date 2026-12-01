"""Model Context Protocol integration: a dependency-free client, a server catalog, and a lifecycle manager."""

from cloudforge.mcp.client import HttpMcpClient, McpError, StdioMcpClient
from cloudforge.mcp.manager import McpManager

__all__ = ["HttpMcpClient", "McpError", "McpManager", "StdioMcpClient"]
