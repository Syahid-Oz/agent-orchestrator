"""Review and verification engine."""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from ..core.engine import Orchestrator


class ReviewEngine:
    def __init__(self, orchestrator: Orchestrator):
        self.orchestrator = orchestrator

    def request(self, task_id: str, reviewer_agent_id: str) -> str:
        return self.orchestrator.request_review(task_id, reviewer_agent_id)

    def submit(self, task_id: str, reviewer_agent_id: str, verdict: str, comments: str = "", issues: Optional[List[str]] = None):
        return self.orchestrator.submit_review(task_id, reviewer_agent_id, verdict, comments, issues)

    def verify_project(self, project_id: str) -> Dict[str, Any]:
        return self.orchestrator.verify_project(project_id)
