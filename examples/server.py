"""Read-only MCP server for a local document profile."""

from typing import Any

from mcp.server.fastmcp import FastMCP

from arcloom_documents import search_documents
from arcloom.contracts import ToolInvocation


server = FastMCP("arcloom-documents", log_level="ERROR")


@server.tool()
def search_policy(query: str) -> dict[str, Any]:
    """Look up policy passages in the lesson documents."""
    if not query.strip():
        raise ValueError("Enter at least one search term.")
    return dict(search_documents({"query": query}, ToolInvocation("mcp", 1, 1)))


if __name__ == "__main__":
    server.run(transport="stdio")
