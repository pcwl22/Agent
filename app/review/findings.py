"""Finding aggregation, role adjustments and rewrite suggestions."""

from __future__ import annotations

from app.models import Finding, FindingType, ReviewPerspective, SourceType
from app.review_roles import (
    ReviewRoleProfile,
    get_review_role,
    normalize_review_perspective,
    role_risk_score,
)


def _merge_findings(
    rule_findings: list[Finding],
    span_findings: list[Finding],
    llm_findings: list[Finding],
    role: ReviewRoleProfile | None = None,
) -> list[Finding]:
    """
    合并规则发现与 LLM 发现,并去重。

    去重策略:规则发现优先(确定性、有法规依据)。当 LLM 发现与某条规则发现
    指向"同一条款 + 同一类型"时,视为重复,丢弃 LLM 的那条,避免报告冗余。

    重新分配连续 id,保证报告内 id 唯一有序。
    """
    role = role or get_review_role(ReviewPerspective.NEUTRAL)
    merged: list[Finding] = []
    for finding in [*rule_findings, *span_findings, *llm_findings]:
        _attach_role_adjustments(finding, role)
        _attach_rewrite_suggestion(finding, role)
        target = _aggregation_target(finding, merged)
        if target is not None:
            target.metadata.setdefault("aggregated_findings", []).append(
                _related_finding_payload(finding)
            )
            existing_basis = {
                (basis.source, basis.section, basis.excerpt)
                for basis in target.legal_basis
            }
            for basis in finding.legal_basis:
                identity = (basis.source, basis.section, basis.excerpt)
                if identity not in existing_basis:
                    target.legal_basis.append(basis)
                    existing_basis.add(identity)
            if finding.risk_level.weight > target.risk_level.weight:
                target.metadata.setdefault(
                    "aggregation_original_risk_level",
                    target.risk_level.value,
                )
                target.risk_level = finding.risk_level
                _attach_role_adjustments(target, role)
            continue
        merged.append(finding)

    merged.sort(
        key=lambda x: (
            x.risk_level.weight,
            1 if x.evidence.source_type == SourceType.RULE else 0,
        ),
        reverse=True,
    )

    for i, f in enumerate(merged, start=1):
        f.id = f"f-{i:03d}"
    return merged


def _fallback_merge_findings(
    rule_findings: list[Finding],
    span_findings: list[Finding],
    llm_findings: list[Finding],
    role: ReviewRoleProfile,
) -> list[Finding]:
    """Preserve every finding with safe metadata/IDs when aggregation fails."""
    findings = [*rule_findings, *span_findings, *llm_findings]
    for finding in findings:
        _attach_role_adjustments(finding, role)
        _attach_rewrite_suggestion(finding, role)
    findings.sort(key=lambda item: item.risk_level.weight, reverse=True)
    for index, finding in enumerate(findings, start=1):
        finding.id = f"f-{index:03d}"
    return findings


def _attach_role_adjustments(finding: Finding, role: ReviewRoleProfile) -> None:
    score, topic, weight = role_risk_score(finding, role)
    finding.metadata.setdefault("review_role", role.role_code)
    finding.metadata.setdefault("role_label", role.label)
    finding.metadata.setdefault("base_risk_weight", finding.risk_level.weight)
    finding.metadata["role_risk_score"] = score
    finding.metadata["role_risk_weight"] = weight
    if topic:
        finding.metadata["role_risk_topic"] = topic


def _attach_rewrite_suggestion(
    finding: Finding, role: ReviewRoleProfile | None = None
) -> None:
    if finding.metadata.get("rewrite_suggestion"):
        return
    role = role or get_review_role(ReviewPerspective.NEUTRAL)
    finding.metadata["rewrite_suggestion"] = _rewrite_template(finding, role)


def _rewrite_template(finding: Finding, role: ReviewRoleProfile | None = None) -> str:
    role = role or get_review_role(ReviewPerspective.NEUTRAL)
    rule_id = finding.evidence.rule_id or ""
    title = finding.title
    if rule_id == "R-PATTERN-UNILATERAL-CHANGE":
        if role.perspective == ReviewPerspective.PARTY_A:
            return "建议条款：乙方不得单方解除、变更或调整服务范围、交付标准、费用或期限；确需调整的，应提前书面说明理由并经甲方书面确认。"
        if role.perspective == ReviewPerspective.PARTY_B:
            return "建议条款：甲方不得单方解除、变更或调整需求、验收标准、付款节点或费用；确需调整的，应经双方协商一致，并相应顺延期限或补偿乙方合理成本。"
        return "建议条款：任何一方解除、变更或调整本合同项下权利义务，应提前书面通知对方，并经双方协商一致；法律规定或本合同明确约定的解除情形除外。"
    if rule_id == "R-PATTERN-IP-ASSIGNMENT":
        if role.perspective == ReviewPerspective.PARTY_A:
            return "建议条款：项目成果知识产权归属应与付款范围、交付清单和验收结果对应；甲方取得业务使用、维护、审计和必要再许可权利，乙方背景技术另行列明。"
        if role.perspective == ReviewPerspective.PARTY_B:
            return "建议条款：乙方保留背景知识产权、通用技术、工具组件和可复用经验；项目成果转让或授权范围以甲方已付款且附件明确列明的交付物为限。"
        return "建议条款：双方各自保留其背景知识产权。项目成果知识产权归属应按双方贡献和付款范围约定；乙方至少保留为履行、维护和复用通用技术所需的非排他使用权。"
    if rule_id == "R-PATTERN-EXCLUSIVE":
        return "建议条款：如需排他合作，应明确排他地域、业务范围、期限和最低采购/业绩条件；未满足条件时，受限方有权恢复与第三方合作。"
    if rule_id == "R-PATTERN-PENALTY-RATE-TOTAL":
        if role.perspective == ReviewPerspective.PARTY_A:
            return "建议条款：乙方违约或逾期交付的，每逾期一日按合同总金额的万分之三支付违约金，累计违约金总额不超过合同总金额的20%，且不影响守约方要求赔偿直接损失的权利。"
        if role.perspective == ReviewPerspective.PARTY_B:
            return "建议条款：任一方逾期付款或违约的，经守约方书面催告满5个工作日仍未纠正的，按违约部分对应价款的每日万分之三支付违约金，累计违约金总额不超过合同总金额的20%。"
        return "建议条款：任一方违约导致对方损失的，应当承担与实际直接损失相匹配的违约责任；双方明确约定违约金累计上限不超过合同总金额的20%，并设5个工作日书面催告宽限期。"
    if rule_id == "R-PATTERN-PENALTY-RATE-DAILY":
        return "建议条款：任一方逾期履行的，自逾期满5个工作日起，按逾期未付金额或未交付对应价款的每日万分之三支付违约金，累计违约金上限不超过合同总金额的20%。"
    if rule_id == "R-PATTERN-PAYMENT-CYCLE":
        return "建议条款：甲方应在收到乙方合规发票及对应交付验收凭证后30日内支付相应款项；逾期支付超过5个工作日的，按应付未付款项的每日万分之三支付逾期利息。"
    if rule_id == "R-PRESENCE-INSURANCE":
        return "建议条款：乙方应根据服务风险维持商业责任保险或双方约定的其他保险，并在甲方合理要求时提供有效保单或保险凭证。"
    if rule_id == "R-PRESENCE-AUDIT":
        return "建议条款：甲方可在合理提前通知后，对与本合同履行、费用结算或合规义务相关的记录进行检查；双方应对审计中获悉的信息承担保密义务。"
    if "验收" in title:
        if role.perspective == ReviewPerspective.PARTY_A:
            return "建议条款：验收标准、资料清单、整改期限和复验方式应明确；甲方可在发现重大或隐蔽瑕疵后要求整改，并将通过验收作为付款前提。"
        if role.perspective == ReviewPerspective.PARTY_B:
            return "建议条款：甲方应在收到交付物后约定期限内一次性提出书面验收意见；逾期未反馈或已投入使用的，视为通过验收。"
        return "建议条款：验收标准、验收流程、整改期限和复验方式以附件《验收标准》为准；甲方应在收到交付物后约定期限内出具书面验收意见，逾期未反馈视为通过验收。"
    if "缺陷" in title:
        return "建议条款：重大缺陷是指导致核心功能不可用、系统无法正常运行、重大数据错误或安全事件的缺陷；一般缺陷不影响上线或付款节点，但乙方应在约定期限内修复。"
    if "管辖" in title or "争议" in title:
        return "建议条款：因本合同产生的争议，双方应先友好协商；协商不成的，提交被告所在地或合同履行地有管辖权的人民法院处理，或提交双方约定仲裁机构仲裁。"
    if finding.finding_type == FindingType.MISSING_CLAUSE:
        return f"建议条款：请补充“{finding.title.replace('缺少', '')}”相关条款，明确适用范围、触发条件、双方义务、违约后果和例外情形。"
    if role.perspective != ReviewPerspective.NEUTRAL:
        return f"{role.suggestion_prefix} 原建议：{finding.suggestion}"
    return f"建议条款：{finding.suggestion}"


def _aggregation_target(finding: Finding, merged: list[Finding]) -> Finding | None:
    if finding.evidence.source_type == SourceType.SPAN or finding.clause_id is None:
        return None
    for target in merged:
        if target.evidence.source_type == SourceType.SPAN:
            continue
        if target.evidence.source_type == finding.evidence.source_type:
            continue
        if target.clause_id != finding.clause_id:
            continue
        if _same_topic(target, finding):
            return target
    return None


def _same_topic(a: Finding, b: Finding) -> bool:
    topics = (
        "知识产权",
        "验收",
        "缺陷",
        "解除",
        "终止",
        "管辖",
        "争议",
        "违约",
        "保密",
        "付款",
        "许可",
        "变更",
        "解释权",
        "排他",
        "独家",
        "责任",
        "赔偿",
        "税费",
        "转嫁",
    )

    def title_topics(finding: Finding) -> set[str]:
        return {topic for topic in topics if topic in finding.title}

    # Detail text often explains several related risks at once.  Only the
    # independently authored titles are stable enough to decide aggregation.
    a_topics = title_topics(a)
    b_topics = title_topics(b)
    if not a_topics or not b_topics:
        return False
    return a_topics == b_topics or a_topics.issubset(b_topics) or b_topics.issubset(a_topics)


def _related_finding_payload(finding: Finding) -> dict:
    return {
        "title": finding.title,
        "risk_level": finding.risk_level.value,
        "source_type": finding.evidence.source_type.value,
        "detail": finding.detail,
        "suggestion": finding.suggestion,
        "quote": finding.evidence.quote,
        "rewrite_suggestion": finding.metadata.get("rewrite_suggestion", ""),
    }


def _normalize_review_perspective(value: ReviewPerspective | str) -> ReviewPerspective:
    return normalize_review_perspective(value)
