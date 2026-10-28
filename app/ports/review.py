"""Review capabilities required by application services."""
from __future__ import annotations

from typing import Protocol

from app.models import ReviewPerspective, ReviewReport
from app.rule_engine import RuleEngine


class RuleEngineOwner(Protocol):
    rule_engine: RuleEngine


class ContractReviewer(RuleEngineOwner, Protocol):
    def review(
        self,
        data: bytes,
        filename: str,
        *,
        use_span_extraction: bool = False,
        review_perspective: ReviewPerspective | str = ReviewPerspective.NEUTRAL,
    ) -> ReviewReport: ...
