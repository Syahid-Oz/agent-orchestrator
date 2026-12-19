"""Worker heartbeat tracking and stale detection."""
from __future__ import annotations

import time
from typing import Dict, Optional


class HeartbeatTracker:
    def __init__(self, stale_after: float = 120.0):
        self.stale_after = stale_after
        self._beats: Dict[str, float] = {}

    def beat(self, worker_id: str) -> None:
        self._beats[worker_id] = time.time()

    def last_beat(self, worker_id: str) -> Optional[float]:
        return self._beats.get(worker_id)

    def is_stale(self, worker_id: str, now: Optional[float] = None) -> bool:
        now = now if now is not None else time.time()
        lb = self._beats.get(worker_id)
        if lb is None:
            return True
        return (now - lb) > self.stale_after

    def stale_workers(self, now: Optional[float] = None) -> list:
        now = now if now is not None else time.time()
        return [w for w in self._beats if self.is_stale(w, now)]
