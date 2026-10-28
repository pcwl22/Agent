"""State shared by the supervisor and the four review agents."""

from __future__ import annotations

import operator
from typing import Annotated, Any, TypedDict

from app.models import (
    Clause,
    Finding,
    ReviewPerspective,
    ReviewReport,
    RiskSummary,
    TraceStep,
)
from app.review_roles import ReviewRoleProfile
from app.rule_engine import RuleExecutionSnapshot


class ClauseRetrieval(TypedDict):
    clause_id: str
    documents: list[dict[str, Any]]


class ContractState(TypedDict, total=False):
    contract_id: str
    task_id: str
    tenant_id: str
    user_id: str
    file_path: str
    filename: str
    use_span_extraction: bool
    review_perspective: ReviewPerspective | str
    review_started: float
    report_id: str
    trace: Annotated[list[TraceStep], operator.add]
    risks: Annotated[list[Finding], operator.add]
    completed_agents: list[str]
    current_agent: str
    error: str
    terminal: bool
    rule_snapshot: RuleExecutionSnapshot
    artifact_identity: dict[str, Any]
    role: ReviewRoleProfile
    perspective: ReviewPerspective
    document_text: str
    full_text: str
    clauses: list[Clause]
    clause_categories: list[dict[str, str]]
    retrieved_documents: list[ClauseRetrieval]
    suggestions: list[Any]
    contract_type_code: str
    contract_type_label: str
    rule_findings: list[Finding]
    llm_findings: list[Finding]
    llm_meta: dict[str, Any]
    span_findings: list[Finding]
    merged: list[Finding]
    summary: RiskSummary
    report: ReviewReport
    report_markdown: str
