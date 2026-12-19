"""Retry policies and exponential backoff."""
from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Callable, Any


@dataclass
class RetryPolicy:
    max_attempts: int = 3
    base_delay: float = 1.0
    multiplier: float = 2.0
    max_delay: float = 60.0

    def delay_for(self, attempt: int) -> float:
        # attempt is 1-based next attempt number
        d = self.base_delay * (self.multiplier ** (attempt - 1))
        return min(d, self.max_delay)


def run_with_retry(func: Callable[[], Any], policy: RetryPolicy) -> Any:
    last_exc = None
    for attempt in range(1, policy.max_attempts + 1):
        try:
            return func()
        except Exception as e:
            last_exc = e
            if attempt >= policy.max_attempts:
                break
            time.sleep(policy.delay_for(attempt))
    raise last_exc
