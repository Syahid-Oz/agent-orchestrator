"""Universal agent adapter interface."""
from __future__ import annotations

import asyncio
from abc import ABC, abstractmethod
from datetime import datetime
from typing import Any, Dict, Optional, Set

from ..core.enums import ExecutionStatus
from ..core.models import ExecutionRecord, Task
from ..security.permissions import Permission



class AdapterCapability:
    """Well-known capability names."""
    CODE_GENERATION = "code_generation"
    CODE_REVIEW = "code_review"
    TESTING = "testing"
    DEBUGGING = "debugging"
    PLANNING = "planning"
    REFACTORING = "refactoring"
    DOCUMENTATION = "documentation"
    GIT = "git"


class ExecutionHandle:
    def __init__(self, execution_id: str):
        self.execution_id = execution_id


class AgentAdapter(ABC):
    """Standard interface all agent integrations implement."""

    # Permissions the orchestrator requires for this adapter to run a task.
    required_permissions: Set[Permission] = {Permission.FILE_WRITE}

    def __init__(self, agent_id: str, name: str, provider: str, model: str = ""):

        self.agent_id = agent_id
        self.name = name
        self.provider = provider
        self.model = model

    @property
    @abstractmethod
    def capabilities(self) -> Set[str]:
        ...

    @abstractmethod
    async def health_check(self) -> bool:
        ...

    @abstractmethod
    async def execute(self, task: Task, context: Optional[Dict[str, Any]] = None) -> ExecutionRecord:
        """Execute a task and return a completed/failed ExecutionRecord."""
        ...

    @abstractmethod
    async def get_status(self, execution_id: str) -> ExecutionStatus:
        ...

    @abstractmethod
    async def get_output(self, execution_id: str) -> Optional[Dict[str, Any]]:
        ...

    @abstractmethod
    async def cancel(self, execution_id: str) -> bool:
        ...

    async def report_error(self, execution_id: str, error: str) -> None:
        pass

    def usage_info(self) -> Dict[str, Any]:
        return {}

    def cost_info(self) -> Optional[float]:
        return None

    def to_agent_info(self, priority: int = 50, max_concurrent: int = 1) -> "AgentInfo":
        from ..core.models import AgentInfo
        from ..core.enums import AgentStatus

        return AgentInfo(
            id=self.agent_id,
            name=self.name,
            provider=self.provider,
            model=self.model,
            capabilities=set(self.capabilities),
            status=AgentStatus.AVAILABLE,
            priority=priority,
            max_concurrent=max_concurrent,
        )

    def _make_execution(self, task: Task, agent_id: str, attempt: int = 1) -> ExecutionRecord:
        import uuid

        return ExecutionRecord(
            id=f"exec_{uuid.uuid4().hex[:12]}",
            task_id=task.id,
            agent_id=agent_id,
            status=ExecutionStatus.QUEUED,
            attempt=attempt,
        )
