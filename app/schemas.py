"""API request/response schemas."""
from __future__ import annotations

import re
from typing import Any, Generic, Literal, TypeVar

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.models import FindingType, ReviewPerspective, ReviewStatus, RiskLevel
from app.services import dlp
from app.services.real_sample_labels import (
    overlapping_rule_ids,
    real_sample_label_fingerprint,
)


class ReviewStatusUpdate(BaseModel):
    """更新单条发现的人工审查状态。"""

    status: ReviewStatus
    expected_revision: int | None = None


class ManualFindingCreate(BaseModel):
    """人工补充 AI/规则未识别出的审查发现。"""

    title: str = Field(max_length=300)
    detail: str = Field(max_length=8_000)
    suggestion: str = Field(default="", max_length=8_000)
    risk_level: RiskLevel = RiskLevel.MEDIUM
    finding_type: FindingType = FindingType.RISKY_CLAUSE
    clause_id: str | None = Field(default=None, max_length=200)
    quote: str | None = Field(default=None, max_length=4_000)
    review_status: ReviewStatus = ReviewStatus.CONFIRMED
    expected_revision: int | None = None


class ClauseUpdate(BaseModel):
    text: str = Field(max_length=20_000)
    finding_id: str | None = Field(default=None, max_length=200)
    expected_revision: int | None = None


class HealthResponse(BaseModel):
    status: str = "ok"
    llm_enabled: bool
    auth_enabled: bool
    persistent_store: str
    iteration_auto_promote_enabled: bool
    max_upload_mb: int
    rule_count: int
    rules_ready: bool


class LivenessResponse(BaseModel):
    status: Literal["ok"] = "ok"


class ReadinessResponse(HealthResponse):
    checked_tenants: int
    ready_tenants: int
    checks: dict[str, str] = Field(default_factory=dict)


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
    risk_level: Literal["high", "medium", "low", "info"] | None = None
    reference: str | None = None
    suggestion: str | None = None
    keywords: list[str] | None = None
    any_of: list[str] | None = None
    none_of: list[str] | None = None
    capture_hint: str | None = None
    value_kind: str | None = None
    unit_label: str | None = None
    threshold: float | None = None
    compare: Literal["gt", "gte", "lt", "lte"] | None = None
    contract_types: list[str] | None = None
    exclude_contract_types: list[str] | None = None

    @field_validator("any_of", "none_of")
    @classmethod
    def validate_patterns(cls, patterns: list[str] | None) -> list[str] | None:
        if patterns is None:
            return None
        for pattern in patterns:
            _validate_regex(pattern)
        return patterns

    @field_validator("capture_hint")
    @classmethod
    def validate_capture_hint(cls, pattern: str | None) -> str | None:
        if pattern:
            _validate_regex(pattern)
        return pattern


class RuleVersionSaveRequest(BaseModel):
    message: str = ""


def _validate_regex(pattern: str) -> None:
    if len(pattern) > 1000:
        raise ValueError("正则表达式过长")
    if re.search(r"\([^)]*[+*][^)]*\)[+*{]", pattern):
        raise ValueError("正则表达式包含高风险嵌套量词")
    try:
        re.compile(pattern)
    except re.error as exc:
        raise ValueError(f"无效正则表达式: {exc}") from exc


class RuleTestRequest(BaseModel):
    text: str
    contract_type: str | None = None
    review_perspective: ReviewPerspective = ReviewPerspective.NEUTRAL


def _ensure_disjoint_real_sample_labels(
    expected_rule_ids: list[str],
    must_not_hit: list[str],
) -> None:
    overlap = overlapping_rule_ids(expected_rule_ids, must_not_hit)
    if overlap:
        raise ValueError(
            "同一规则不能同时属于 expected_rule_ids 和 must_not_hit: "
            + ", ".join(overlap)
        )


class RealSampleCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    text: str
    expected_rule_ids: list[str] = []
    must_not_hit: list[str] = []
    source_label: str = "manual"
    review_perspective: ReviewPerspective = ReviewPerspective.NEUTRAL

    @model_validator(mode="after")
    def validate_disjoint_labels(self) -> "RealSampleCreate":
        _ensure_disjoint_real_sample_labels(self.expected_rule_ids, self.must_not_hit)
        return self


class RealSampleUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = None
    text: str | None = None
    expected_rule_ids: list[str] | None = None
    must_not_hit: list[str] | None = None
    source_label: str | None = None
    review_perspective: ReviewPerspective | None = None

    @model_validator(mode="after")
    def validate_disjoint_labels(self) -> "RealSampleUpdate":
        if self.expected_rule_ids is not None and self.must_not_hit is not None:
            _ensure_disjoint_real_sample_labels(self.expected_rule_ids, self.must_not_hit)
        return self


class RealSampleLabelProvenance(BaseModel):
    model_config = ConfigDict(extra="forbid")

    policy: Literal["unlabeled", "partial", "complete"]
    status: Literal["unlabeled", "provisional", "verified"]
    source: Literal["manual", "feedback", "legacy_unknown"]
    derived_from_prediction: bool | None
    label_fingerprint: str = Field(pattern=r"^[0-9a-f]{64}$")
    labeled_by: str | None = None
    labeled_at: str | None = None
    verified_by: str | None = None
    verified_at: str | None = None

    @model_validator(mode="after")
    def validate_verified_state(self) -> "RealSampleLabelProvenance":
        if (self.labeled_by is None) != (self.labeled_at is None):
            raise ValueError("标注主体和标注时间必须同时存在或同时为空")
        if self.status == "verified":
            if self.policy != "complete":
                raise ValueError("verified 样本必须使用 complete label policy")
            if self.derived_from_prediction is not False:
                raise ValueError("prediction-derived 标签不能标记为 verified")
            if not self.labeled_by or not self.labeled_at:
                raise ValueError("verified 样本必须记录标注主体和时间")
            if not self.verified_by or not self.verified_at:
                raise ValueError("verified 样本必须记录验证主体和时间")
            if self.verified_by == self.labeled_by:
                raise ValueError("标注主体和验证主体必须不同")
        elif self.verified_by is not None or self.verified_at is not None:
            raise ValueError("未验证样本不能保留验证主体或时间")
        return self


class RealSampleVerifyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    split: Literal["validation", "holdout"]
    expected_review_perspective: ReviewPerspective = ReviewPerspective.NEUTRAL
    expected_label_fingerprint: str = Field(
        min_length=64,
        max_length=64,
        pattern=r"^[0-9a-f]{64}$",
    )


class RealSampleItem(BaseModel):
    sample_id: str
    name: str
    source_label: str
    review_perspective: ReviewPerspective = ReviewPerspective.NEUTRAL
    redacted_text: str
    expected_rule_ids: list[str] = []
    must_not_hit: list[str] = []
    example_fingerprints: list[str] = []
    source_refs: list[str] = []
    provenance_schema: Literal["real-sample-provenance/v1"] = (
        "real-sample-provenance/v1"
    )
    provenance_version: int = Field(default=1, ge=1)
    split: Literal["quarantine", "train", "validation", "holdout"] = "quarantine"
    label_provenance: RealSampleLabelProvenance
    created_at: str
    @model_validator(mode="before")
    @classmethod
    def default_legacy_provenance(cls, value: Any) -> Any:
        if not isinstance(value, dict):
            return value
        payload = dict(value)
        has_labels = bool(payload.get("expected_rule_ids") or payload.get("must_not_hit"))
        raw_provenance = payload.get("label_provenance")
        if isinstance(raw_provenance, RealSampleLabelProvenance):
            provenance = raw_provenance.model_dump()
        elif isinstance(raw_provenance, dict):
            provenance = dict(raw_provenance)
        else:
            payload.setdefault("split", "quarantine")
            provenance = {
                "policy": "partial" if has_labels else "unlabeled",
                "status": "provisional" if has_labels else "unlabeled",
                "source": "legacy_unknown",
                "derived_from_prediction": None,
                "verified_by": None,
                "verified_at": None,
            }
        provenance.setdefault(
            "label_fingerprint",
            real_sample_label_fingerprint(
                str(payload.get("redacted_text") or ""),
                payload.get("expected_rule_ids") or [],
                payload.get("must_not_hit") or [],
            ),
        )
        provenance.setdefault("labeled_by", None)
        provenance.setdefault("labeled_at", None)
        invalid_verified_identity = provenance.get("status") == "verified" and (
            not provenance.get("labeled_by")
            or not provenance.get("labeled_at")
            or provenance.get("verified_by") == provenance.get("labeled_by")
        )
        if invalid_verified_identity:
            payload["split"] = "quarantine"
            provenance.update(
                {
                    "policy": "partial" if has_labels else "unlabeled",
                    "status": "provisional" if has_labels else "unlabeled",
                    "verified_by": None,
                    "verified_at": None,
                }
            )
        payload["label_provenance"] = provenance
        return payload

    @model_validator(mode="after")
    def validate_label_shape(self) -> "RealSampleItem":
        _ensure_disjoint_real_sample_labels(self.expected_rule_ids, self.must_not_hit)
        has_labels = bool(self.expected_rule_ids or self.must_not_hit)
        if self.label_provenance.policy == "unlabeled" and has_labels:
            raise ValueError("unlabeled 样本不能包含规则标签")
        if self.label_provenance.policy in {"partial", "complete"} and not has_labels:
            raise ValueError("有标签 policy 必须包含至少一条规则标签")
        expected_fingerprint = real_sample_label_fingerprint(
            self.redacted_text,
            self.expected_rule_ids,
            self.must_not_hit,
        )
        if self.label_provenance.label_fingerprint != expected_fingerprint:
            raise ValueError("标签 fingerprint 与当前正文或标签不一致")
        return self

    @field_validator("name", "source_label", "redacted_text", mode="before")
    @classmethod
    def enforce_sample_redaction(cls, value: Any) -> str:
        return dlp.redact_text(str(value or ""))

    @field_validator("example_fingerprints", mode="before")
    @classmethod
    def validate_sample_fingerprints(cls, value: Any) -> list[str]:
        fingerprints = value if isinstance(value, list) else []
        normalized: list[str] = []
        for item in fingerprints:
            digest = str(item).strip().lower()
            if len(digest) != 64 or any(char not in "0123456789abcdef" for char in digest):
                raise ValueError("样本 fingerprint 必须是 SHA-256 十六进制摘要")
            normalized.append(digest)
        return list(dict.fromkeys(normalized))

    @field_validator("source_refs", mode="before")
    @classmethod
    def redact_sample_source_refs(cls, value: Any) -> list[str]:
        refs = value if isinstance(value, list) else []
        return list(
            dict.fromkeys(
                dlp.redact_text(str(item)).strip()
                for item in refs
                if str(item).strip()
            )
        )


class PdfDownloadData(BaseModel):
    schema_version: int = 1
    filename: str
    media_type: str = "application/pdf"
    size: int
    sha256: str
    data_base64: str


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
    trend: list[dict[str, Any]] = []


class EvaluationAggregateSummary(BaseModel):
    cases: int
    passed: int
    failed: int
    average_recall: float
    missed: int
    violations: int
    unexpected: int


class SecurityPolicyResponse(BaseModel):
    auth_enabled: bool
    tenant_isolation: str
    data_redaction: str
    retention_policy: str
    audit_logging: str
    external_llm_processing: str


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
    rule_total: int
    rule_pending: int
    rule_confirmed: int
    rule_dismissed: int


RuleFeedbackPriority = Literal["high", "medium", "low"]
RuleFeedbackAction = Literal["narrow", "promote", "review", "observe"]


class RuleImprovementItem(BaseModel):
    rule_id: str
    title: str
    total: int
    confirmed: int
    dismissed: int
    pending: int
    confirmed_rate: float
    dismissed_rate: float
    priority: RuleFeedbackPriority
    action: RuleFeedbackAction
    recommendation: str


class FeedbackConvertRequest(BaseModel):
    action: RuleFeedbackAction | None = None


class RuleCandidateItem(BaseModel):
    candidate_id: str
    rule_id: str
    title: str
    action: RuleFeedbackAction
    priority: RuleFeedbackPriority
    recommendation: str
    examples: list[str] = []
    example_fingerprints: list[str] = []
    source_refs: list[str] = []
    status: Literal["open", "accepted", "rejected"] = "open"
    source: Literal["manual", "autonomous"] = "manual"
    fingerprint: str | None = None
    created_by: str | None = None
    created_at: str

    @field_validator("title", "recommendation", mode="before")
    @classmethod
    def redact_candidate_text(cls, value: Any) -> str:
        return dlp.redact_text(str(value or ""))

    @field_validator("examples", mode="before")
    @classmethod
    def redact_candidate_examples(cls, value: Any) -> list[str]:
        examples = value if isinstance(value, list) else []
        return dlp.protect_examples(str(item) for item in examples).examples

    @field_validator("source_refs", mode="before")
    @classmethod
    def redact_candidate_source_refs(cls, value: Any) -> list[str]:
        refs = value if isinstance(value, list) else []
        return [dlp.redact_text(str(item)) for item in refs if str(item).strip()]


PageItem = TypeVar("PageItem")


class CursorPage(BaseModel, Generic[PageItem]):
    items: list[PageItem]
    next_cursor: str | None = None
    has_more: bool = False


class RuleCandidateDecisionResult(BaseModel):
    candidate: RuleCandidateItem
    updated_rule: RuleListItem | None = None
    version: dict[str, Any] | None = None
    message: str


class IterationQualityPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid")

    min_cases: int = Field(default=40, ge=40, le=1_000_000)
    max_recall_drop: float = Field(default=0.0, ge=-1.0, le=0.0)
    max_failed_increase: int = Field(default=0, ge=-1_000_000, le=0)
    max_missed_increase: int = Field(default=0, ge=-1_000_000, le=0)
    max_violations_increase: int = Field(default=0, ge=-1_000_000, le=0)
    max_unexpected_increase: int = Field(default=0, ge=-1_000_000, le=0)


class IterationCreateRequest(BaseModel):
    candidate_id: str
    mode: Literal["shadow", "manual", "auto"] = "shadow"
    policy: IterationQualityPolicy | None = None


class IterationApprovalRequest(BaseModel):
    actor: str


class IterationRollbackRequest(BaseModel):
    actor: str
    reason: str


class IterationAutonomousCycleRequest(BaseModel):
    mode: Literal["shadow", "auto"] = "shadow"
    max_candidates: int = 5
    policy: IterationQualityPolicy | None = None


class CanaryCreateRequest(BaseModel):
    traffic_percent: float = Field(default=10.0, ge=0, le=100)
    min_observations: int = Field(default=20, ge=1, le=100_000)
    max_regression_rate: float = Field(default=0.05, ge=0, le=1)
    max_latency_increase_ms: float = Field(default=50.0, ge=0, le=60_000)
