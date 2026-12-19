"""Task cancellation registry."""
from __future__ import annotations

from typing import Set


class CancellationRegistry:
    def __init__(self):
        self._cancelled: Set[str] = set()

    def cancel(self, task_id: str) -> None:
        self._cancelled.add(task_id)

    def is_cancelled(self, task_id: str) -> bool:
        return task_id in self._cancelled

    def clear(self, task_id: str) -> None:
        self._cancelled.discard(task_id)
