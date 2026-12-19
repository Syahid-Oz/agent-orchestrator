"""Configurable review policies."""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Optional


class ReviewMode(str, Enum):
    NONE = "none"
    OPTIONAL = "optional"
    MANDATORY = "mandatory"
    INDEPENDENT = "independent"


@dataclass
class ReviewPolicy:
    mode: ReviewMode = ReviewMode.OPTIONAL
    max_attempts: int = 3
    allow_self_approval: bool = False

    def requires_review(self) -> bool:
        return self.mode in (ReviewMode.MANDATORY, ReviewMode.INDEPENDENT)

    def requires_independent(self) -> bool:
        return self.mode == ReviewMode.INDEPENDENT

    def can_approve(self, reviewer_id: str, author_id: str) -> bool:
        if reviewer_id == author_id and self.mode == ReviewMode.INDEPENDENT:
            return False
        if reviewer_id == author_id and not self.allow_self_approval and self.mode == ReviewMode.MANDATORY:
            return False
        return True

    def rejection_allows_reassign(self, attempt: int) -> bool:
        return attempt < self.max_attempts
