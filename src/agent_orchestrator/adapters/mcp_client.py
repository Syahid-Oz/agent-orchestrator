"""MCP-based agent adapter: connects to an MCP server over stdio."""
from __future__ import annotations

import asyncio
from typing import Any, Dict, Optional, Set

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from ..core.enums import ExecutionStatus
from ..core.models import Task
from .base import AgentAdapter
from ..security.permissions import Permission


class MCPAgentAdapter(AgentAdapter):
    required_permissions = {Permission.MCP_TOOL}
    def __init__(
        self,
        agent_id: str,
        name: str = "MCP Agent",
        command: str = "python",
        args: Optional[list] = None,
        capabilities: Optional[Set[str]] = None,
        tool_name: str = "do_work",
    ):
        super().__init__(agent_id, name, provider="mcp", model="mcp-1")
        self._caps = capabilities or {"code_generation", "code_review"}
        self.command = command
        self.args = args or []
        self.tool_name = tool_name
        self._executions: Dict[str, Dict[str, Any]] = {}

    @property
    def capabilities(self) -> Set[str]:
        return set(self._caps)

    async def _call_tool(self, tool: str, arguments: dict) -> dict:
        params = StdioServerParameters(command=self.command, args=self.args)
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                result = await session.call_tool(tool, arguments)
                # result.content is list of content; extract text/json
                out = {}
                for c in result.content:
                    if hasattr(c, "text"):
                        import json

                        try:
                            out = json.loads(c.text)
                        except Exception:
                            out = {"text": c.text}
                return out

    async def health_check(self) -> bool:
        try:
            params = StdioServerParameters(command=self.command, args=self.args)
            async with stdio_client(params) as (read, write):
                async with ClientSession(read, write) as session:
                    await session.initialize()
                    await session.list_tools()
            return True
        except Exception:
            return False

    async def execute(self, task, context=None):
        import datetime

        ex = self._make_execution(task, self.agent_id)
        ex.status = ExecutionStatus.RUNNING
        ex.started_at = datetime.datetime.now(datetime.timezone.utc)
        try:
            result = await self._call_tool(self.tool_name, {"task_id": task.id, "title": task.title})
            ex.status = ExecutionStatus.SUCCEEDED
            ex.output = result
        except Exception as e:
            ex.status = ExecutionStatus.FAILED
            ex.error = str(e)
        ex.completed_at = datetime.datetime.now(datetime.timezone.utc)
        self._executions[ex.id] = {"status": ex.status, "output": ex.output, "error": ex.error}
        return ex

    async def get_status(self, execution_id):
        info = self._executions.get(execution_id, {})
        return info.get("status", ExecutionStatus.QUEUED)

    async def get_output(self, execution_id):
        info = self._executions.get(execution_id, {})
        return info.get("output")

    async def cancel(self, execution_id):
        return False
