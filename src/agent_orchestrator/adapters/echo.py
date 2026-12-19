"""Echo agent adapter: simulates work, useful for tests and demos."""
from __future__ import annotations

import asyncio
from typing import Any, Dict, Optional, Set

from ..core.enums import ExecutionStatus
from ..core.models import Task
from .base import AgentAdapter
from ..security.permissions import Permission


class EchoAgentAdapter(AgentAdapter):
    required_permissions = {Permission.FILE_WRITE}
    def __init__(
        self,
        agent_id: str,
        name: str = "Echo Agent",
        capabilities: Optional[Set[str]] = None,
        delay: float = 0.05,
        should_fail: bool = False,
        output_factory=None,
    ):
        super().__init__(agent_id, name, provider="echo", model="echo-1")
        self._caps = capabilities or {"code_generation", "testing", "documentation"}
        self.delay = delay
        self.should_fail = should_fail
        self.output_factory = output_factory
        self._executions: Dict[str, Dict[str, Any]] = {}

    @property
    def capabilities(self) -> Set[str]:
        return set(self._caps)

    async def health_check(self) -> bool:
        return True

    async def execute(self, task, context=None):
        ex = self._make_execution(task, self.agent_id, attempt=task.attempts + 1 if hasattr(task, "attempts") else 1)
        ex.status = ExecutionStatus.RUNNING
        ex.started_at = __import__("datetime").datetime.now(__import__("datetime").timezone.utc)
        self._executions[ex.id] = {"status": ex.status, "task": task}
        await asyncio.sleep(self.delay)
        if self.should_fail:
            ex.status = ExecutionStatus.FAILED
            ex.error = "Simulated failure"
        else:
            ex.status = ExecutionStatus.SUCCEEDED
            if self.output_factory:
                ex.output = self.output_factory(task)
            else:
                ex.output = {"summary": f"Completed: {task.title}", "files_changed": []}
        ex.completed_at = __import__("datetime").datetime.now(__import__("datetime").timezone.utc)
        self._executions[ex.id] = {"status": ex.status, "output": ex.output, "error": ex.error}
        return ex

    async def get_status(self, execution_id):
        info = self._executions.get(execution_id, {})
        return info.get("status", ExecutionStatus.QUEUED)

    async def get_output(self, execution_id):
        info = self._executions.get(execution_id, {})
        return info.get("output")

    async def cancel(self, execution_id):
        info = self._executions.get(execution_id)
        if info:
            info["status"] = ExecutionStatus.CANCELLED
            return True
        return False
