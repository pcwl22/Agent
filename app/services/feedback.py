"""Pure feedback analysis shared by HTTP routes and autonomous governance."""
from __future__ import annotations

from typing import Any

from app.api_helpers import list_stored_reports
from app.schemas import RuleImprovementItem


def rule_improvements(store: Any) -> list[RuleImprovementItem]:
    buckets: dict[str, dict[str, Any]] = {}
    for report in list_stored_reports(store=store):
        for finding in report.findings:
            rule_id = finding.evidence.rule_id
            if not rule_id or finding.evidence.source_type.value == "span":
                continue
            if finding.review_status.value not in {"pending", "confirmed", "dismissed"}:
                continue
            bucket = buckets.setdefault(
                rule_id,
                {
                    "rule_id": rule_id,
                    "title": finding.title,
                    "confirmed": 0,
                    "dismissed": 0,
                    "pending": 0,
                },
            )
            bucket[finding.review_status.value] = bucket.get(finding.review_status.value, 0) + 1

    items: list[RuleImprovementItem] = []
    for bucket in buckets.values():
        dismissed = int(bucket.get("dismissed", 0))
        confirmed = int(bucket.get("confirmed", 0))
        pending = int(bucket.get("pending", 0))
        total = confirmed + dismissed + pending
        if total == 0:
            continue
        priority, action, recommendation = rule_feedback_decision(
            total=total,
            confirmed=confirmed,
            dismissed=dismissed,
            pending=pending,
        )
        items.append(
            RuleImprovementItem(
                rule_id=str(bucket["rule_id"]),
                title=str(bucket["title"]),
                total=total,
                confirmed=confirmed,
                dismissed=dismissed,
                pending=pending,
                confirmed_rate=rate(confirmed, total),
                dismissed_rate=rate(dismissed, total),
                priority=priority,
                action=action,
                recommendation=recommendation,
            )
        )
    priority_weight = {"high": 3, "medium": 2, "low": 1}
    action_weight = {"narrow": 4, "promote": 3, "review": 2, "observe": 1}
    return sorted(
        items,
        key=lambda item: (
            priority_weight[item.priority],
            action_weight[item.action],
            item.dismissed_rate,
            item.confirmed_rate,
            item.total,
        ),
        reverse=True,
    )[:20]


def feedback_examples_for_rule(rule_id: str, action: str, store: Any) -> list[str]:
    return unique_examples(
        [item["text"] for item in feedback_evidence_for_rule(rule_id, action, store)]
    )


def feedback_evidence_for_rule(rule_id: str, action: str, store: Any) -> list[dict[str, str]]:
    """Return raw in-memory evidence plus content-free provenance references.

    Callers must pass ``text`` through the DLP persistence gate.  Keeping the
    extraction raw here allows the review UI and DLP detector to retain enough
    context while making the write boundary explicit.
    """
    target_statuses = {"dismissed"} if action == "narrow" else {"confirmed"}
    evidence: list[dict[str, str]] = []
    for report in list_stored_reports(store=store):
        clauses = {clause.id: clause.text for clause in report.clauses}
        for finding in report.findings:
            if finding.evidence.rule_id != rule_id:
                continue
            if finding.review_status.value not in target_statuses:
                continue
            text = clauses.get(finding.clause_id or "") or finding.evidence.quote or ""
            text = text.strip()
            if text:
                clause_ref = finding.clause_id or "quote"
                evidence.append(
                    {
                        "text": text,
                        "source_ref": (
                            f"report:{report.report_id}/finding:{finding.id}/clause:{clause_ref}"
                        ),
                    }
                )
    return evidence[:50]


def rate(part: int, total: int) -> float:
    return round(part / total, 2) if total else 0.0


def rule_feedback_decision(
    *, total: int, confirmed: int, dismissed: int, pending: int
) -> tuple[str, str, str]:
    confirmed_rate = rate(confirmed, total)
    dismissed_rate = rate(dismissed, total)
    if dismissed >= 2 and dismissed_rate >= 0.5:
        priority = "high" if total >= 3 else "medium"
        return priority, "narrow", "误报占比较高，建议收窄触发条件、补充排除词或降低风险等级"
    if confirmed >= 2 and confirmed_rate >= 0.6:
        priority = "high" if confirmed >= 3 else "medium"
        return priority, "promote", "有效命中稳定，建议沉淀为高优先级样本并保留当前规则"
    if pending >= 2 and pending >= confirmed + dismissed:
        return "medium", "review", "待审查较多，建议先集中审查后再决定调参方向"
    return "low", "observe", "样本量仍少，建议继续积累人工审查记录"


def unique_examples(examples: list[str]) -> list[str]:
    seen: set[str] = set()
    output: list[str] = []
    for text in examples:
        key = " ".join(text.split())
        if key in seen:
            continue
        seen.add(key)
        output.append(text)
    return output[:10]
