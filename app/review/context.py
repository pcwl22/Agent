"""Capabilities used by review stages, independent of graph assembly."""

from __future__ import annotations

from collections.abc import Callable
from typing import Protocol, TypeVar

from app.llm_reviewer import LLMReviewer
from app.models import Finding, ReviewReport, TraceStep
from app.review_roles import ReviewRoleProfile
from app.rule_engine import RuleEngine

T = TypeVar("T")


class ReviewContext(Protocol):
    tenant_id: str
    rule_engine: RuleEngine
    llm_reviewer: LLMReviewer

    def _step(
        self,
        trace: list[TraceStep],
        name: str,
        fn: Callable[[], T],
        summary: Callable[[T], str],
        default: T | Callable[[], T] | None = None,
        error_code: str | None = None,
    ) -> T: ...

    def _merge_findings(
        self,
        rule_findings: list[Finding],
        span_findings: list[Finding],
        llm_findings: list[Finding],
        role: ReviewRoleProfile | None = None,
    ) -> list[Finding]: ...

    def _fallback_merge_findings(
        self,
        rule_findings: list[Finding],
        span_findings: list[Finding],
        llm_findings: list[Finding],
        role: ReviewRoleProfile,
    ) -> list[Finding]: ...

    def _observe_review(self, report: ReviewReport, started_at: float) -> None: ...
