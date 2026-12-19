"""Tiny MCP server used as a stand-in agent worker for integration testing."""
from __future__ import annotations

import asyncio

from mcp.server.fastmcp import FastMCP

mcp = FastMCP("worker-agent")


@mcp.tool()
def do_work(task_id: str, title: str) -> dict:
    return {"task_id": task_id, "title": title, "status": "done", "files_changed": ["README.md"]}


@mcp.tool()
def review(task_id: str) -> dict:
    return {"task_id": task_id, "verdict": "approved", "comments": "looks good"}


if __name__ == "__main__":
    mcp.run()
