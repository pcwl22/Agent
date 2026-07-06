"""API request/response schemas."""
from __future__ import annotations

from typing import Any

from pydantic import BaseModel

from app.models import ReviewStatus


class ReviewStatusUpdate(BaseModel):
    """更新单条发现的人工复核状态。"""

    status: ReviewStatus


class ClauseUpdate(BaseModel):
    text: str
    finding_id: str | None = None


class HealthResponse(BaseModel):
    status: str = "ok"
    llm_enabled: bool
    span_extraction_available: bool
    span_extraction_default_enabled: bool
    span_extraction_provider: str
    span_extraction_local_model: str
    span_extraction_status: str = ""
    span_extraction_error: str = ""
    auth_enabled: bool
    persistent_store: str


class ReportListItem(BaseModel):
    report_id: str
    contract_name: str
    contract_type: str
    created_at: str
    total_findings: int
    high: int
    medium: int
    low: int
    info: int


class RuleListItem(BaseModel):
    id: str
    name: str
    type: str
    finding_type: str
    risk_level: str
    enabled: bool
    reference: str = ""
    suggestion: str = ""
    keywords: list[str] = []
    any_of: list[str] = []
    capture_hint: str = ""
    threshold: float | None = None
    compare: str = ""
    contract_types: list[str] = []


class RuleUpdate(BaseModel):
    enabled: bool | None = None
    name: str | None = None
    risk_level: str | None = None
    reference: str | None = None
    suggestion: str | None = None
    keywords: list[str] | None = None
    any_of: list[str] | None = None
    capture_hint: str | None = None
    threshold: float | None = None
    compare: str | None = None
    contract_types: list[str] | None = None


class RuleVersionSaveRequest(BaseModel):
    message: str = ""


class RuleTestRequest(BaseModel):
    text: str


class RealSampleCreate(BaseModel):
    name: str
    text: str
    expected_rule_ids: list[str] = []
    must_not_hit: list[str] = []
    source_label: str = "manual"


class RealSampleItem(BaseModel):
    sample_id: str
    name: str
    source_label: str
    redacted_text: str
    expected_rule_ids: list[str] = []
    must_not_hit: list[str] = []
    created_at: str


class EvaluationCaseResult(BaseModel):
    file: str
    recall: float
    passed: bool
    matched: list[str]
    missed: list[str]
    violations: list[str]
    unexpected: list[str]


class EvaluationSummary(BaseModel):
    cases: int
    passed: int
    failed: int
    average_recall: float
    missed: int
    violations: int
    unexpected: int
    results: list[EvaluationCaseResult]
    cuad_available: bool
    cuad_documents: int = 0
    cuad_qas: int = 0
    cuad_answers: int = 0
    trend: list[dict[str, Any]] = []


class SecurityPolicyResponse(BaseModel):
    auth_enabled: bool
    tenant_isolation: str
    data_redaction: str
    retention_policy: str
    audit_logging: str


class FeedbackSummary(BaseModel):
    reports: int
    findings: int
    pending: int
    confirmed: int
    dismissed: int
    resolved: int
    span_findings: int
    span_confirmed: int
    span_dismissed: int
    span_average_confidence: float
    rule_confirmed: int
    rule_dismissed: int


class RuleImprovementItem(BaseModel):
    rule_id: str
    title: str
    confirmed: int
    dismissed: int
    resolved: int
    pending: int
    recommendation: str
