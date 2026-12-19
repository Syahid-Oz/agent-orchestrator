"""Task scheduler."""
from __future__ import annotations

import asyncio
from typing import Any, Dict, List, Optional

from ..core.engine import Orchestrator


class TaskScheduler:
    def __init__(self, orchestrator: Orchestrator):
        self.orchestrator = orchestrator

    async def run_project(self, project_id: str, max_rounds: int = 10) -> Dict[str, Any]:
        for _ in range(max_rounds):
            res = await self.orchestrator.run_ready_tasks(project_id)
            # check if any pending/assigned/running remain
            tasks = self.orchestrator.list_tasks(project_id)
            remaining = [t for t in tasks if t.status.value in ("pending", "assigned", "running", "in_review", "blocked")]
            if not remaining:
                break
            # if no progress this round, break
            if not res:
                break
        return self.orchestrator.verify_project(project_id)
