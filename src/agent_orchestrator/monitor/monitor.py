"""Execution monitor."""
from __future__ import annotations

import asyncio
from typing import Any, Dict, List, Optional

from ..core.engine import Orchestrator
from ..core.models import Task


class ExecutionMonitor:
    def __init__(self, orchestrator: Orchestrator):
        self.orchestrator = orchestrator

    async def watch(self, interval: float = 5.0, stop_event: Optional[asyncio.Event] = None):
        stop_event = stop_event or asyncio.Event()
        while not stop_event.is_set():
            # recover interrupted and stale workers
            try:
                self.orchestrator.recover_interrupted()
            except Exception:
                pass
            try:
                self.orchestrator.recover_stale_workers()
            except Exception:
                pass
            await asyncio.sleep(interval)

    def status_summary(self, project_id: str) -> Dict[str, Any]:
        tasks = self.orchestrator.list_tasks(project_id)
        from collections import Counter

        c = Counter(t.status.value for t in tasks)
        return {"project_id": project_id, "task_counts": dict(c), "total": len(tasks)}
