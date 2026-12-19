"""Agent communication bus (delegates to orchestrator)."""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from ..core.models import Message


class CommunicationBus:
    def __init__(self, orchestrator):
        self.orchestrator = orchestrator

    def send(self, project_id: str, sender_id: str, content: Dict[str, Any], recipient_id: Optional[str] = None, task_id: Optional[str] = None, mtype: str = "notification") -> Message:
        return self.orchestrator.send_message(project_id, sender_id, content, recipient_id=recipient_id, task_id=task_id, mtype=mtype)

    def inbox(self, recipient_id: str, project_id: Optional[str] = None) -> List[Message]:
        return self.orchestrator.list_messages(project_id=project_id, recipient_id=recipient_id)

    def broadcast(self, project_id: str, sender_id: str, content: Dict[str, Any]) -> Message:
        return self.send(project_id, sender_id, content, mtype="notification")
