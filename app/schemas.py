"""API request/response schemas."""
from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel

from app.models import FindingType, ReviewPerspective, ReviewStatus, RiskLevel


class ReviewStatusUpdate(BaseModel):
    """更新单条发现的人工复核状态。"""

    status: ReviewStatus


class ManualFindingCreate(BaseModel):
    """人工补充 AI/规则未识别出的审查发现。"""

    title: str
    detail: str
    suggestion: str = ""
    risk_level: RiskLevel = RiskLevel.MEDIUM
    finding_type: FindingType = FindingType.RISKY_CLAUSE
    clause_id: str | None = None
    quote: str | None = None
    review_status: ReviewStatus = ReviewStatus.CONFIRMED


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


class ContractTypeOption(BaseModel):
    value: str
    label: str


class RuleListItem(BaseModel):
    id: str
    display_id: str
    language: Literal["zh", "en"]
    name: str
    type: str
    finding_type: str
    risk_level: str
    enabled: bool
    reference: str = ""
    suggestion: str = ""
    keywords: list[str] = []
    any_of: list[str] = []
    none_of: list[str] = []
    capture_hint: str = ""
    value_kind: str = ""
    unit_label: str = ""
    threshold: float | None = None
    compare: str = ""
    contract_types: list[str] = []
    exclude_contract_types: list[str] = []
    applicable_contract_types: list[str] = []


class RuleUpdate(BaseModel):
    enabled: bool | None = None
    name: str | None = None
    risk_level: str | None = None
    reference: str | None = None
    suggestion: str | None = None
    keywords: list[str] | None = None
    any_of: list[str] | None = None
    none_of: list[str] | None = None
    capture_hint: str | None = None
    value_kind: str | None = None
    unit_label: str | None = None
    threshold: float | None = None
    compare: str | None = None
    contract_types: list[str] | None = None
    exclude_contract_types: list[str] | None = None


class RuleVersionSaveRequest(BaseModel):
    message: str = ""


class RuleTestRequest(BaseModel):
    text: str
    contract_type: str | None = None
    review_perspective: ReviewPerspective = ReviewPerspective.NEUTRAL


class RealSampleCreate(BaseModel):
    name: str
    text: str
    expected_rule_ids: list[str] = []
    must_not_hit: list[str] = []
    source_label: str = "manual"


class RealSampleUpdate(BaseModel):
    name: str | None = None
    text: str | None = None
    expected_rule_ids: list[str] | None = None
    must_not_hit: list[str] | None = None
    source_label: str | None = None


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
    total: int
    confirmed: int
    dismissed: int
    resolved: int
    pending: int
    confirmed_rate: float
    dismissed_rate: float
    priority: Literal["high", "medium", "low"]
    action: Literal["narrow", "promote", "review", "observe"]
    recommendation: str


class FeedbackConvertRequest(BaseModel):
    action: Literal["narrow", "promote", "review", "observe"] | None = None


class RuleCandidateItem(BaseModel):
    candidate_id: str
    rule_id: str
    title: str
    action: Literal["narrow", "promote", "review", "observe"]
    priority: Literal["high", "medium", "low"]
    recommendation: str
    examples: list[str] = []
    status: Literal["open", "accepted", "rejected"] = "open"
    created_at: str


class RuleCandidateDecisionResult(BaseModel):
    candidate: RuleCandidateItem
    updated_rule: RuleListItem | None = None
    version: dict[str, Any] | None = None
    message: str
