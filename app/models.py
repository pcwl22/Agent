"""
数据模型 (pydantic schemas)

这是整个系统的核心契约:
- LLM 的结构化输出必须符合这里的 schema(校验失败则重试)
- 规则引擎、报告、API 全部复用这些模型
- 每一条审查发现 (Finding) 都必须带"依据来源",保证可审计
"""
from __future__ import annotations

import hashlib
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Optional

from pydantic import BaseModel, Field, computed_field, model_validator


# --------------------------------------------------------------------------- #
# 枚举
# --------------------------------------------------------------------------- #
class RiskLevel(str, Enum):
    """风险等级。顺序即严重程度,便于排序汇总。"""

    HIGH = "high"      # 高危:可能造成重大损失/法律风险
    MEDIUM = "medium"  # 中危:需关注、建议修改
    LOW = "low"        # 低危:提示性
    INFO = "info"      # 提示:非风险,仅供参考

    @property
    def weight(self) -> int:
        return {"high": 3, "medium": 2, "low": 1, "info": 0}[self.value]


class FindingType(str, Enum):
    """审查发现的类型。"""

    RISKY_CLAUSE = "risky_clause"      # 存在风险的条款
    MISSING_CLAUSE = "missing_clause"  # 缺失的必备条款
    AMBIGUOUS = "ambiguous"            # 表述模糊/有歧义
    UNFAVORABLE = "unfavorable"        # 对我方不利
    COMPLIANCE = "compliance"          # 合规性问题
    SPAN_EVIDENCE = "span_evidence"    # Span 模型定位到的证据片段


class SourceType(str, Enum):
    """依据来源类型 —— 保证每条发现可追溯。"""

    RULE = "rule"    # 命中规则库中的某条规则
    LLM = "llm"      # 由 LLM 判断(需人工复核)
    SPAN = "span"    # 由 Span 抽取模型定位证据
    HYBRID = "hybrid"  # 规则触发 + LLM 补充说明
    MANUAL = "manual"  # 人工补充的发现


class ReviewStatus(str, Enum):
    """人工复核状态 —— 产品化的人工确认门。"""

    PENDING = "pending"      # 待复核
    CONFIRMED = "confirmed"  # 确认风险
    DISMISSED = "dismissed"  # 误报忽略
    RESOLVED = "resolved"    # 已处理


class PipelineStatus(str, Enum):
    """Machine-readable completeness of one review execution."""

    COMPLETE = "complete"
    DEGRADED = "degraded"
    FAILED = "failed"
    LEGACY_UNKNOWN = "legacy_unknown"


class ReviewPerspective(str, Enum):
    """审查视角。决定“我方”是中立、甲方还是乙方。"""

    NEUTRAL = "neutral"  # 中立视角:不预设我方
    PARTY_A = "party_a"  # 甲方视角:重点识别对甲方不利的安排
    PARTY_B = "party_b"  # 乙方视角:重点识别对乙方不利的安排

    @property
    def label(self) -> str:
        return {
            "neutral": "中立视角",
            "party_a": "甲方视角",
            "party_b": "乙方视角",
        }[self.value]


class JobStatus(str, Enum):
    """异步审查任务状态。"""

    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    DEAD_LETTER = "dead_letter"


# --------------------------------------------------------------------------- #
# 条款
# --------------------------------------------------------------------------- #
class Clause(BaseModel):
    """切分后的合同条款。"""

    id: str = Field(..., description="条款唯一 id,如 c-001")
    index: int = Field(..., description="在文档中的顺序")
    heading: Optional[str] = Field(None, description="条款标题,如 '第五条 付款方式'")
    text: str = Field(..., description="条款正文")
    char_start: int = Field(0, description="在原文中的起始字符位置,用于前端定位高亮")
    char_end: int = Field(0, description="在原文中的结束字符位置")


# --------------------------------------------------------------------------- #
# 审查发现
# --------------------------------------------------------------------------- #
class Evidence(BaseModel):
    """依据来源 —— 每条发现必须能说清'凭什么'。"""

    source_type: SourceType
    rule_id: Optional[str] = Field(None, description="命中的规则 id")
    reference: Optional[str] = Field(
        None, description="引用依据,如法规条文、内部规则说明"
    )
    quote: Optional[str] = Field(None, description="命中的原文片段")


class LegalBasis(BaseModel):
    """Verified retrieval reference attached to a finding."""

    source: str
    section: str
    excerpt: str


class Finding(BaseModel):
    """一条审查发现。这是产出物的最小单元。"""

    id: str = Field(..., description="发现唯一 id,如 f-001")
    finding_type: FindingType
    risk_level: RiskLevel
    title: str = Field(..., description="一句话概括,如 '付款周期超过 60 天'")
    detail: str = Field(..., description="问题说明")
    suggestion: str = Field(..., description="修改建议")

    clause_id: Optional[str] = Field(
        None, description="关联条款 id;缺失条款类发现可为空"
    )
    evidence: Evidence = Field(..., description="依据来源,保证可审计")
    legal_basis: list[LegalBasis] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(
        default_factory=dict,
        description="机器可读附加信息,如 Span 置信度、模型名、阈值判断等。",
    )

    review_status: ReviewStatus = Field(
        default=ReviewStatus.PENDING, description="人工复核状态"
    )


# --------------------------------------------------------------------------- #
# LLM 结构化输出契约
# --------------------------------------------------------------------------- #
class LLMFinding(BaseModel):
    """
    LLM 单条输出的约束 schema。

    刻意比 Finding 简单:LLM 只负责判断内容,id / evidence 的组装
    由编排器完成,避免把系统内部字段交给模型自由发挥。
    """

    finding_type: FindingType
    risk_level: RiskLevel
    title: str
    detail: str
    suggestion: str
    quote: Optional[str] = Field(None, description="支撑判断的原文片段")


class LLMReviewOutput(BaseModel):
    """LLM 对单个条款的完整输出。findings 为空表示该条款无问题。"""

    findings: list[LLMFinding] = Field(default_factory=list)


# --------------------------------------------------------------------------- #
# 报告
# --------------------------------------------------------------------------- #
class RiskSummary(BaseModel):
    """风险分级汇总。"""

    high: int = 0
    medium: int = 0
    low: int = 0
    info: int = 0
    total: int = 0

    @classmethod
    def from_findings(cls, findings: list[Finding]) -> "RiskSummary":
        s = cls()
        for f in findings:
            setattr(s, f.risk_level.value, getattr(s, f.risk_level.value) + 1)
        s.total = len(findings)
        return s


class TraceStep(BaseModel):
    """全链路 trace 的一步 —— 可观测性的载体。"""

    step: str = Field(..., description="步骤名,如 parse / rule_engine / llm_review")
    detail: str = Field(..., description="发生了什么")
    status: str = "success"
    error_code: Optional[str] = None
    duration_ms: Optional[float] = None
    timestamp: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class ReviewReport(BaseModel):
    """最终审查报告 —— 对外展示的产出物。"""

    report_id: str
    schema_version: str = "1.4"
    revision: int = 1
    contract_name: str
    contract_type: str = "通用商务合同"
    review_perspective: ReviewPerspective = ReviewPerspective.NEUTRAL
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    source_sha256: str = ""
    current_text_sha256: str = ""
    parser_version: str = "parser-1.1"
    rule_version: str = ""
    rule_revision: Optional[int] = None
    rule_artifact_sha256: str = ""
    rule_artifact_status: str = "legacy"
    rule_artifact_key_id: str = ""
    llm_provider: str = "deepseek"
    llm_model: str = ""
    prompt_version: str = ""
    llm_stats: dict[str, Any] = Field(default_factory=dict)
    pipeline_status: PipelineStatus = PipelineStatus.LEGACY_UNKNOWN
    degraded_steps: list[str] = Field(default_factory=list)
    error_codes: list[str] = Field(default_factory=list)
    rule_engine_executed: bool = False
    modification_history: list[dict[str, Any]] = Field(default_factory=list)

    full_text: str = Field(..., description="合同全文,前端据此渲染高亮")
    clauses: list[Clause] = Field(default_factory=list)
    findings: list[Finding] = Field(default_factory=list)
    summary: RiskSummary = Field(default_factory=RiskSummary)

    trace: list[TraceStep] = Field(default_factory=list, description="全链路执行轨迹")

    @model_validator(mode="before")
    @classmethod
    def backfill_legacy_content_metadata(cls, value: Any) -> Any:
        if not isinstance(value, dict):
            return value
        data = dict(value)
        if "schema_version" not in data:
            data["schema_version"] = "1.1"
        if "pipeline_status" not in data:
            data["pipeline_status"] = PipelineStatus.LEGACY_UNKNOWN.value
        if "updated_at" not in data and data.get("created_at") is not None:
            data["updated_at"] = data["created_at"]
        if not data.get("current_text_sha256") and isinstance(data.get("full_text"), str):
            data["current_text_sha256"] = hashlib.sha256(
                data["full_text"].encode("utf-8")
            ).hexdigest()
        return data

    def sorted_findings(self) -> list[Finding]:
        """按风险严重程度降序排列,方便前端优先展示高危项。"""
        return sorted(self.findings, key=lambda f: f.risk_level.weight, reverse=True)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def risk_score(self) -> int | None:
        """Deterministic attention score, recalculated after human review edits."""
        if self.pipeline_status != PipelineStatus.COMPLETE:
            return None
        weights = {RiskLevel.HIGH: 25, RiskLevel.MEDIUM: 10, RiskLevel.LOW: 3, RiskLevel.INFO: 0}
        return min(100, sum(weights[f.risk_level] for f in self.findings
                            if f.review_status in {ReviewStatus.PENDING, ReviewStatus.CONFIRMED}))


class ReviewJob(BaseModel):
    """异步审查任务。"""

    job_id: str
    status: JobStatus
    filename: str
    payload_path: Optional[str] = None
    use_span_extraction: bool = False
    review_perspective: ReviewPerspective = ReviewPerspective.NEUTRAL
    report_id: Optional[str] = None
    error: Optional[str] = None
    attempts: int = 0
    max_attempts: int = 3
    next_run_at: Optional[datetime] = None
    last_error_code: Optional[str] = None
    last_error_at: Optional[datetime] = None
    dead_lettered_at: Optional[datetime] = None
    lease_owner: Optional[str] = None
    lease_expires_at: Optional[datetime] = None
    heartbeat_at: Optional[datetime] = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    # A manual requeue starts a new timing cycle; attempts remains cumulative.
    enqueued_at: Optional[datetime] = None
    first_started_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    cycle_attempts: Optional[int] = None


class AuditLogEntry(BaseModel):
    """审计日志。"""

    id: Optional[int] = None
    tenant_id: Optional[str] = None
    tenant_sequence: Optional[int] = None
    prev_hash: Optional[str] = None
    event_hash: Optional[str] = None
    action: str
    resource_type: str
    resource_id: str
    detail: dict[str, Any] = Field(default_factory=dict)
    actor_id: Optional[str] = None
    credential_id: Optional[str] = None
    request_id: Optional[str] = None
    request_method: Optional[str] = None
    request_path: Optional[str] = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
