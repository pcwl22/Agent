"""Review role profiles used across the contract review pipeline.

The public API still accepts ``review_perspective`` for compatibility, but the
pipeline treats it as a role profile so rules, prompts, span retrieval,
scoring, and rewrite suggestions can move together.
"""
from __future__ import annotations

from dataclasses import dataclass

from app.models import Finding, ReviewPerspective, RiskLevel


@dataclass(frozen=True)
class ReviewRoleProfile:
    """Role-aware review policy shared by all review stages."""

    perspective: ReviewPerspective
    role_code: str
    label: str
    self_aliases: tuple[str, ...]
    counterparty_aliases: tuple[str, ...]
    prompt_focus: str
    span_categories: tuple[str, ...]
    risk_weights: dict[str, float]
    suggestion_prefix: str


_ALL_SPAN_CATEGORIES = (
    "Price Restrictions",
    "Termination For Convenience",
    "Most Favored Nation",
    "Non Compete",
)

_ROLE_PROFILES: dict[ReviewPerspective, ReviewRoleProfile] = {
    ReviewPerspective.NEUTRAL: ReviewRoleProfile(
        perspective=ReviewPerspective.NEUTRAL,
        role_code="neutral",
        label="中立视角",
        self_aliases=(),
        counterparty_aliases=(),
        prompt_focus="不预设我方，客观识别条款本身的法律风险、履行风险和表述缺陷。",
        span_categories=_ALL_SPAN_CATEGORIES,
        risk_weights={},
        suggestion_prefix="建议以双方权利义务平衡、可执行、可举证为原则调整。",
    ),
    ReviewPerspective.PARTY_A: ReviewRoleProfile(
        perspective=ReviewPerspective.PARTY_A,
        role_code="party_a",
        label="甲方视角",
        self_aliases=("甲方", "委托人", "出租人", "买方", "采购方", "发包人", "用人单位"),
        counterparty_aliases=("乙方", "受托人", "承租人", "卖方", "供应商", "承包人", "劳动者"),
        prompt_focus=(
            "把甲方视为我方，重点识别削弱甲方验收、付款控制、交付质量、"
            "审计追踪、解除权和救济权的安排。"
        ),
        span_categories=(
            "Termination For Convenience",
            "Most Favored Nation",
            "Price Restrictions",
        ),
        risk_weights={
            "payment": 1.15,
            "acceptance": 1.2,
            "audit": 1.15,
            "delivery": 1.15,
            "termination": 1.1,
        },
        suggestion_prefix="从甲方利益出发，建议强化验收、付款控制、交付质量、审计权和违约救济。",
    ),
    ReviewPerspective.PARTY_B: ReviewRoleProfile(
        perspective=ReviewPerspective.PARTY_B,
        role_code="party_b",
        label="乙方视角",
        self_aliases=("乙方", "受托人", "承租人", "卖方", "供应商", "承包人", "劳动者"),
        counterparty_aliases=("甲方", "委托人", "出租人", "买方", "采购方", "发包人", "用人单位"),
        prompt_focus=(
            "把乙方视为我方，重点识别加重乙方责任、拖延付款、验收无期限、"
            "无限责任、排除合理成本和限制复用能力的安排。"
        ),
        span_categories=(
            "Price Restrictions",
            "Non Compete",
            "Termination For Convenience",
        ),
        risk_weights={
            "payment": 1.25,
            "liability": 1.25,
            "acceptance": 1.15,
            "ip": 1.2,
            "non_compete": 1.2,
        },
        suggestion_prefix="从乙方利益出发，建议明确付款期限、验收时限、责任上限、例外情形和可复用权利。",
    ),
}

_RISK_BASE_SCORE = {
    RiskLevel.HIGH: 90,
    RiskLevel.MEDIUM: 60,
    RiskLevel.LOW: 30,
    RiskLevel.INFO: 10,
}

_TOPIC_KEYWORDS = {
    "payment": ("付款", "支付", "价款", "账期", "发票", "结算", "费用"),
    "acceptance": ("验收", "确认", "视为", "交付", "整改", "复验"),
    "audit": ("审计", "检查", "记录", "凭证", "留存", "追踪"),
    "delivery": ("交付", "质量", "缺陷", "工期", "服务水平"),
    "termination": ("解除", "终止", "单方", "变更", "调整"),
    "liability": ("责任", "赔偿", "连带", "全部损失", "间接损失", "违约金"),
    "ip": ("知识产权", "源代码", "源文件", "成果", "许可", "复用"),
    "non_compete": ("竞业", "排他", "独家", "非招揽", "限制"),
}


def normalize_review_perspective(value: ReviewPerspective | str) -> ReviewPerspective:
    if isinstance(value, ReviewPerspective):
        return value
    try:
        return ReviewPerspective(value)
    except ValueError:
        return ReviewPerspective.NEUTRAL


def get_review_role(value: ReviewPerspective | str) -> ReviewRoleProfile:
    return _ROLE_PROFILES[normalize_review_perspective(value)]


def role_prompt_text(role: ReviewRoleProfile) -> str:
    if role.perspective == ReviewPerspective.NEUTRAL:
        return f"{role.label}。{role.prompt_focus}"
    return (
        f"{role.label}。我方别名:{'、'.join(role.self_aliases)}；"
        f"对方别名:{'、'.join(role.counterparty_aliases)}。"
        f"{role.prompt_focus} 修改建议必须站在我方利益提出，同时保留可谈判的平衡表述。"
    )


def role_topic_for_finding(finding: Finding) -> str | None:
    text = f"{finding.title} {finding.detail} {finding.suggestion} {finding.evidence.rule_id or ''}"
    for topic, keywords in _TOPIC_KEYWORDS.items():
        if any(keyword in text for keyword in keywords):
            return topic
    return None


def role_risk_score(finding: Finding, role: ReviewRoleProfile) -> tuple[int, str | None, float]:
    base = _RISK_BASE_SCORE[finding.risk_level]
    topic = role_topic_for_finding(finding)
    weight = role.risk_weights.get(topic or "", 1.0)
    return round(base * weight), topic, weight
