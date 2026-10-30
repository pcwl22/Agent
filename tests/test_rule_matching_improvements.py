"""
规则匹配改进的回归测试 —— 把每个漏检/误报修复固化下来。

这些用例全部基于 `tests/fixtures/contracts/real/` 25 份真实合同暴露的问题(见 eval/diagnose_rules.py):
中文数字/全角漏检、日费率阈值错误、当事人称谓写死、presence 误报、
上下文盲区误报、合同类型误判、英文规则不进入中文运行时规则库。

纯规则引擎 + 文本解析,不依赖 LLM / 数据库,可离线快速回归。
"""
from __future__ import annotations

import pytest

from app.contract_taxonomy import infer_contract_type
from app.agent import _attach_rewrite_suggestion
from app.models import Evidence, Finding, FindingType, ReviewPerspective, RiskLevel, SourceType
from app.parser import split_clauses
from app.review_roles import get_review_role, role_risk_score
from app.rule_engine import RuleEngine, _compare_desc, _threshold_hit
from app.text_normalize import (
    normalize_for_match,
    parse_cn_number,
    parse_daily_rate,
    parse_duration_days,
    parse_rate_percent,
)

_RULES = "rules/general_commercial"


def _hits(text: str, contract_type: str = "general_commercial") -> set[str]:
    engine = RuleEngine(_RULES)
    findings = engine.run(text, split_clauses(text), contract_type=contract_type)
    return {f.evidence.rule_id for f in findings if f.evidence.rule_id}


@pytest.mark.parametrize(
    ("value", "threshold", "compare", "expected"),
    [
        (10, 10, "gte", True),
        (11, 10, "gte", True),
        (9, 10, "gte", False),
        (10, 10, "lte", True),
        (9, 10, "lte", True),
        (11, 10, "lte", False),
    ],
)
def test_threshold_comparison_supports_inclusive_bounds(
    value: float,
    threshold: float,
    compare: str,
    expected: bool,
):
    assert _threshold_hit(value, threshold, compare) is expected


def test_threshold_comparison_describes_inclusive_bounds():
    assert _compare_desc("gte") == "达到或超过"
    assert _compare_desc("lte") == "达到或低于"


# --------------------------------------------------------------------------- #
# 建议1:文本规范化 + 中文数值解析
# --------------------------------------------------------------------------- #
def test_normalize_fullwidth_to_halfwidth_is_length_preserving():
    src = "２０％（甲方）"
    norm = normalize_for_match(src)
    assert norm == "20%(甲方)"
    assert len(norm) == len(src)  # 长度守恒,匹配区间可切回原文


def test_parse_chinese_numbers():
    assert parse_cn_number("十五") == 15
    assert parse_cn_number("九十") == 90
    assert parse_cn_number("一百二十") == 120
    assert parse_cn_number("零点五") == 0.5
    assert parse_cn_number("零点零五") == 0.05


def test_parse_rate_percent_covers_chinese_fraction_forms():
    assert parse_rate_percent(normalize_for_match("万分之五")) == 0.05
    assert parse_rate_percent(normalize_for_match("千分之二")) == 0.2
    assert parse_rate_percent(normalize_for_match("百分之四十")) == 40
    assert parse_rate_percent(normalize_for_match("违约金20％")) == 20  # 全角％


def test_parse_daily_rate_anchors_to_daily_marker():
    # 同一条款含总额比例(20%)与日费率(万分之五),日费率解析应取日标记之后的费率
    assert parse_daily_rate(
        normalize_for_match("违约金金额为应补偿金额的20%,并按每日万分之五")
    ) == 0.05


def test_parse_duration_days_ignores_year_in_dates():
    # 「2027年6月30日」是日期,不应把日号 30 读成 30 天;直接挂在天/日上的数才算
    assert parse_duration_days(normalize_for_match("验收合格后90日内支付")) == 90
    assert parse_duration_days(normalize_for_match("2027年6月30日前完成交付")) is None
    assert parse_duration_days(normalize_for_match("最迟应于2026年3月31日前支付全部款项")) is None
    assert parse_duration_days(normalize_for_match("乙方应在30个工作日内交付")) == 30


# --------------------------------------------------------------------------- #
# 建议2:违约金日费率 / 总额比例阈值分离
# --------------------------------------------------------------------------- #
def test_penalty_daily_rate_flags_high_daily_rate():
    # 每日0.5% 年化约182%,应命中日费率规则(修正前 0.5<30 被漏判)
    hits = _hits("逾期付款的,应按每日0.5%支付违约金。")
    assert "R-PATTERN-PENALTY-RATE-DAILY" in hits


def test_penalty_daily_standard_rate_not_flagged():
    # 万分之五(0.05%/日)是常见惯例上限,等于阈值不应命中(gt)
    hits = _hits("逾期付款的,每逾期一日按欠款万分之五支付违约金。")
    assert "R-PATTERN-PENALTY-RATE-DAILY" not in hits


def test_penalty_total_ratio_threshold():
    assert "R-PATTERN-PENALTY-RATE-TOTAL" in _hits("违约方应支付合同总额50%的违约金。")
    assert "R-PATTERN-PENALTY-RATE-TOTAL" not in _hits("违约方应支付合同总额20%的违约金。")


# --------------------------------------------------------------------------- #
# 建议3:当事人称谓别名宏 ${PARTY}
# --------------------------------------------------------------------------- #
def test_party_alias_matches_non_jia_yi_parties():
    # 写死甲乙方会漏检「成果归委托人所有」这类称谓
    assert "R-PATTERN-IP-ASSIGNMENT" in _hits("本项目全部开发成果归属于委托人。")


# --------------------------------------------------------------------------- #
# 建议4:presence 误报压制
# --------------------------------------------------------------------------- #
def test_lease_subject_not_falsely_missing():
    # 租赁合同用「房屋/租赁物」表达标的,不应误报缺失标的条款
    text = "甲方将其房屋出租给乙方使用,租赁物为商业办公楼。租金每月一万元。"
    assert "R-PRESENCE-SUBJECT" not in _hits(text, contract_type="lease")


def test_confidential_not_required_for_gift_contract():
    # 赠与合同本就不必然涉及保密,不应误报缺失保密条款
    text = "赠与人将其名下财产无偿赠与受赠人,受赠人表示接受。"
    assert "R-PRESENCE-CONFIDENTIAL" not in _hits(text, contract_type="gift")


# --------------------------------------------------------------------------- #
# 建议5:none_of / exclude_contract_types 压制上下文盲区误报
# --------------------------------------------------------------------------- #
def test_joint_liability_not_flagged_in_guarantee_contract():
    # 担保合同里「连带责任」是合同本质,不应报高危
    text = "保证人对主债务承担连带责任保证,保证范围包括本金及利息。"
    assert "R-PATTERN-UNLIMITED-LIABILITY" not in _hits(text, contract_type="guarantee")
    # 但在普通合同里仍应命中
    assert "R-PATTERN-UNLIMITED-LIABILITY" in _hits(
        "乙方应对甲方的全部损失承担连带责任。", contract_type="technical_service"
    )


def test_exclusivity_not_flagged_in_franchise_contract():
    text = "被特许人在授权区域内独家经营特许人品牌。"
    assert "R-PATTERN-EXCLUSIVE" not in _hits(text, contract_type="franchise")
    assert "R-PATTERN-EXCLUSIVE" in _hits(
        "乙方承诺独家向甲方供货。", contract_type="purchase"
    )


# --------------------------------------------------------------------------- #
# 建议6:合同类型加权识别
# --------------------------------------------------------------------------- #
def test_infer_contract_type_weighted_scoring():
    cases = {
        "仓储保管合同.txt": "warehousing",
        "合伙合同.txt": "partnership",
        "股权转让协议.txt": "equity_transfer",
        "特许经营（加盟）合同.txt": "franchise",
        "行纪合同.txt": "commission",
        "技术服务合同.txt": "technical_service",
        "供用电合同.txt": "utility",
    }
    for filename, expected in cases.items():
        code, _ = infer_contract_type(filename, "")
        assert code == expected, f"{filename} -> {code}, 期望 {expected}"


def test_confidentiality_clause_does_not_misclassify_as_nda():
    # 含保密条款的软件服务合同不应因「商业秘密」被误判为保密协议
    text = "乙方向甲方提供软件订阅服务与系统维护。双方对商业秘密承担保密义务。"
    code, _ = infer_contract_type("软件订阅服务协议.txt", text)
    assert code == "technical_service"


# --------------------------------------------------------------------------- #
# 建议7:运行时规则库不维护并行英文确定性规则
# --------------------------------------------------------------------------- #
def test_english_rules_do_not_fire_on_chinese_contract():
    text = "本协议是一份 agreement,由甲方与乙方签订。"
    chinese_hits = _hits(text, contract_type="technical_service")
    assert not any(rid.startswith("R-EN") for rid in chinese_hits)


def test_english_text_does_not_load_legacy_english_rules():
    text = "This Agreement is governed by the laws of New York."
    hits = _hits(text)
    assert not any(rid.startswith("R-EN") for rid in hits)


# --------------------------------------------------------------------------- #
# 建议8:付款周期不误报交付日期
# --------------------------------------------------------------------------- #
def test_payment_cycle_does_not_flag_delivery_date():
    # 「交付期限:2027年6月30日前完成交付」是交付日期,不是>60天账期,不应命中
    text = "交付期限:2027年6月30日前完成交付。"
    assert "R-PATTERN-PAYMENT-CYCLE" not in _hits(text)


def test_payment_cycle_flags_long_real_payment_term():
    assert "R-PATTERN-PAYMENT-CYCLE" in _hits("甲方应在收到发票后90日内付款。")


def test_review_perspective_filters_party_specific_rule_hits():
    engine = RuleEngine(_RULES)

    party_a_favor = "甲方有权单方调整服务范围和费用标准。"
    party_b_favor = "乙方有权单方调整服务范围和费用标准。"

    neutral_hits = {
        f.evidence.rule_id
        for f in engine.run(
            party_a_favor,
            split_clauses(party_a_favor),
            review_perspective=ReviewPerspective.NEUTRAL,
        )
    }
    assert "R-PATTERN-UNILATERAL-CHANGE" in neutral_hits

    party_a_hits = {
        f.evidence.rule_id
        for f in engine.run(
            party_a_favor,
            split_clauses(party_a_favor),
            review_perspective=ReviewPerspective.PARTY_A,
        )
    }
    party_b_hits = {
        f.evidence.rule_id
        for f in engine.run(
            party_a_favor,
            split_clauses(party_a_favor),
            review_perspective=ReviewPerspective.PARTY_B,
        )
    }
    assert "R-PATTERN-UNILATERAL-CHANGE" not in party_a_hits
    assert "R-PATTERN-UNILATERAL-CHANGE" in party_b_hits

    party_a_risk_hits = {
        f.evidence.rule_id
        for f in engine.run(
            party_b_favor,
            split_clauses(party_b_favor),
            review_perspective=ReviewPerspective.PARTY_A,
        )
    }
    party_b_safe_hits = {
        f.evidence.rule_id
        for f in engine.run(
            party_b_favor,
            split_clauses(party_b_favor),
            review_perspective=ReviewPerspective.PARTY_B,
        )
    }
    assert "R-PATTERN-UNILATERAL-CHANGE" in party_a_risk_hits
    assert "R-PATTERN-UNILATERAL-CHANGE" not in party_b_safe_hits


def test_review_role_profile_centralizes_aliases_and_scope():
    role = get_review_role("party_b")

    assert role.role_code == "party_b"
    assert "乙方" in role.self_aliases
    assert "甲方" in role.counterparty_aliases
    assert role.risk_weights["payment"] > 1


def test_rule_findings_include_role_metadata_and_impacted_side():
    engine = RuleEngine(_RULES)
    text = "甲方有权单方调整服务范围和费用标准。"
    findings = engine.run(
        text,
        split_clauses(text),
        review_perspective=ReviewPerspective.PARTY_B,
    )
    finding = next(f for f in findings if f.evidence.rule_id == "R-PATTERN-UNILATERAL-CHANGE")

    assert finding.metadata["review_role"] == "party_b"
    assert finding.metadata["role_label"] == "乙方视角"
    assert finding.metadata["impacted_side"] == "self"


def test_rewrite_suggestion_changes_with_review_role():
    finding = Finding(
        id="f-001",
        finding_type=FindingType.UNFAVORABLE,
        risk_level=RiskLevel.HIGH,
        title="单方变更风险",
        detail="甲方有权单方调整需求。",
        suggestion="建议限制单方变更。",
        clause_id="c-001",
        evidence=Evidence(
            source_type=SourceType.RULE,
            rule_id="R-PATTERN-UNILATERAL-CHANGE",
            reference="测试",
            quote="甲方有权单方调整需求。",
        ),
    )

    _attach_rewrite_suggestion(finding, get_review_role("party_b"))

    assert "甲方不得单方" in finding.metadata["rewrite_suggestion"]
    assert "补偿乙方合理成本" in finding.metadata["rewrite_suggestion"]


def test_role_risk_score_applies_topic_weight():
    finding = Finding(
        id="f-001",
        finding_type=FindingType.UNFAVORABLE,
        risk_level=RiskLevel.MEDIUM,
        title="付款周期过长",
        detail="甲方在收到发票后90日内付款。",
        suggestion="建议缩短付款期限。",
        clause_id="c-001",
        evidence=Evidence(source_type=SourceType.RULE, rule_id="R-PATTERN-PAYMENT-CYCLE"),
    )

    score, topic, weight = role_risk_score(finding, get_review_role("party_b"))

    assert topic == "payment"
    assert weight > 1
    assert score > 60


# --------------------------------------------------------------------------- #
# 第二轮真实样本扩充: 75 份真实合同新增高频表达
# --------------------------------------------------------------------------- #
def test_second_round_flags_deemed_acceptance_by_use():
    text = "甲方继续使用、转售、投入运营、向第三方提交或办理报销结算的，视为对相应阶段予以确认。"
    assert "R-PATTERN-DEEMED-ACCEPTANCE" in _hits(text)


def test_second_round_flags_source_file_exclusion():
    text = "源文件、源代码、可编辑底稿、商标使用和再许可权未在附件列明的，均不视为转让。"
    assert "R-PATTERN-SOURCE-FILE-EXCLUSION" in _hits(text, contract_type="technical_development")


def test_second_round_flags_repurchase_and_valuation_adjustment():
    text = "业绩承诺、回购和估值调整不得违反公司资本维持及强制性监管要求。"
    assert "R-PATTERN-REPURCHASE-VALUATION" in _hits(text, contract_type="investment")


def test_second_round_flags_deposit_forfeiture():
    text = "逾期超过15日的，甲方有权单方解除本合同，没收全部租赁保证金，并收回房屋。"
    assert "R-PATTERN-DEPOSIT-FORFEITURE" in _hits(text, contract_type="lease")


def test_second_round_flags_non_compete_or_non_solicit():
    text = "合伙人违反竞业禁止义务的，应将所得收益归合伙项目所有，并赔偿因此给合伙项目造成的损失。"
    assert "R-PATTERN-NON-COMPETE-RESTRICTION" in _hits(text, contract_type="partnership")


def test_second_round_flags_high_total_penalty_cap():
    text = "违约金总额不超过运费总额的50%。"
    assert "R-PATTERN-PENALTY-RATE-TOTAL" in _hits(text, contract_type="logistics")


# --------------------------------------------------------------------------- #
# 第三轮真实样本扩充: 125 份真实合同新增高频表达
# --------------------------------------------------------------------------- #
def test_third_round_flags_non_contract_payment_account():
    text = "如通过个人微信、私人账户或非合同主体账户收款，付款方有权要求加盖公章的授权文件。"
    assert "R-PATTERN-NON-CONTRACT-PAYMENT-ACCOUNT" in _hits(text)


def test_third_round_flags_open_ended_settlement():
    text = "本合同金额为暂定人民币玖拾贰万捌仟元，按实际批次、面积、工程量或服务记录结算。"
    assert "R-PATTERN-OPEN-ENDED-SETTLEMENT" in _hits(text)


def test_third_round_flags_evidence_by_performance_facts():
    text = "双方应保留订单、报价、验收、交接、发票、付款、通知和项目群沟通记录；单一文件缺失时，可结合实际履行事实认定。"
    assert "R-PATTERN-EVIDENCE-BY-PERFORMANCE" in _hits(text)


def test_third_round_extends_deemed_acceptance_to_performance_fact_basis():
    text = "继续使用、转售、投入运营、申请备案或据此向第三方收款的，可作为确认履行的事实依据；重大或隐蔽瑕疵除外。"
    assert "R-PATTERN-DEEMED-ACCEPTANCE" in _hits(text)


# --------------------------------------------------------------------------- #
# 第四轮真实样本扩充: 175 份真实合同新增高频表达
# --------------------------------------------------------------------------- #
def test_fourth_round_flags_major_change_requires_written_confirmation():
    text = "涉及价款、期限、担保、解除和权利转让的重大变更，应采用书面确认。"
    assert "R-PATTERN-MAJOR-CHANGE-WRITTEN-CONFIRMATION" in _hits(text)


def test_fourth_round_flags_third_party_dependency_proof():
    text = "任何一方依赖第三方审批、平台接口、物业配合、银行放款或行政备案的，应及时告知进展并保存证明。"
    assert "R-PATTERN-THIRD-PARTY-DEPENDENCY-PROOF" in _hits(text)


def test_fourth_round_flags_sensitive_data_and_chat_retention():
    text = "双方应保护客户资料、价格政策、经营数据、技术文档、账号权限和融资资料。业务群沟通记录不得私自删除。"
    hits = _hits(text)
    assert "R-PATTERN-SENSITIVE-DATA-ACCOUNT-PERMISSION" in hits
    assert "R-PATTERN-CHAT-RECORD-RETENTION" in hits


def test_fourth_round_extends_deemed_acceptance_to_operation_and_accounting():
    text = "继续使用、转售、装修入场、系统上线、申请备案、向第三方请款或进行财务入账的，可作为相应阶段已确认的事实依据。"
    assert "R-PATTERN-DEEMED-ACCEPTANCE" in _hits(text)


# --------------------------------------------------------------------------- #
# 第五轮真实样本扩充: 250 份真实合同新增高频表达
# --------------------------------------------------------------------------- #
def test_fifth_round_flags_electronic_record_as_audit_material():
    text = "本合同、附件、报价、订单、交接单、验收记录、对账单、发票、付款流水、通知回执及双方确认的电子记录共同构成审计材料。"
    assert "R-PATTERN-ELECTRONIC-RECORD-EVIDENCE" in _hits(text)


def test_fifth_round_flags_improper_benefit_transfer():
    text = "双方不得以咨询费、返利、借款、礼品卡等方式向对方人员输送不当利益。"
    assert "R-PATTERN-IMPROPER-BENEFIT-TRANSFER" in _hits(text)


def test_fifth_round_flags_broad_enforcement_costs():
    text = "违约方应承担整改、继续履行、违约金和合理维权费用。"
    assert "R-PATTERN-BROAD-ENFORCEMENT-COSTS" in _hits(text)


def test_fifth_round_extends_payment_account_and_deemed_acceptance_forms():
    text = "个人账户、关联方账户或临时二维码收款须另附盖章授权。继续使用、转售、上线、入场装修、申请备案、向第三方请款或财务入账的，可作为阶段确认事实。"
    hits = _hits(text)
    assert "R-PATTERN-NON-CONTRACT-PAYMENT-ACCOUNT" in hits
    assert "R-PATTERN-DEEMED-ACCEPTANCE" in hits


def test_fifth_round_extends_third_party_dependency_coordination():
    text = "涉及第三方审批、物业配合、银行放款、平台接口或行政备案的，负有协调义务的一方应及时说明进展并保留证明。"
    assert "R-PATTERN-THIRD-PARTY-DEPENDENCY-PROOF" in _hits(text)


def test_real_franchise_exclusive_authorization_hits_license_scope_rule():
    text = "甲方不得在特许区域内授权开设第二家品牌加盟店或直营店。"
    assert "R-PATTERN-IP-LICENSE-SCOPE" in _hits(text, contract_type="franchise")


def test_real_contracting_grant_back_hits_reverse_license_rule():
    text = "乙方对技术资料所做的改良、优化方案，其知识产权归甲方所有（即成果回授）。"
    assert "R-PATTERN-REVERSE-LICENSE" in _hits(text, contract_type="contracting")


def test_real_property_committee_direct_right_hits_third_party_beneficiary_rule():
    text = "乙方逾期未整改的，业主委员会有权要求减免相应期间的物业服务费。"
    assert "R-PATTERN-THIRD-PARTY-BENEFICIARY" in _hits(
        text, contract_type="property_service"
    )


# --------------------------------------------------------------------------- #
# 第六轮修复: 实测确认的漏检/误报回归(none_of 矛盾、跨句缝合、presence 大小写、
# 阈值降级、日期误判、双向解除)
# --------------------------------------------------------------------------- #
def test_payment_cycle_flags_acceptance_anchored_long_term():
    # 修复前: none_of 含「验收/交付…N日」与 any_of 锚词自相矛盾,
    # 验收/交付锚定的长账期被整条否决,系统性漏检
    assert "R-PATTERN-PAYMENT-CYCLE" in _hits("甲方应在验收合格后90日内支付合同价款。")
    assert "R-PATTERN-PAYMENT-CYCLE" in _hits("甲方应在收到交付物后90日内支付款项。")


def test_payment_cycle_still_suppresses_delivery_deadline_durations():
    # 「90日内完成整改」是履行期限而非账期,同句 none_of 应压制
    assert "R-PATTERN-PAYMENT-CYCLE" not in _hits(
        "乙方应在收到通知后90日内完成整改，整改费用由乙方支付。"
    )


def test_sentence_scoped_none_of_does_not_leak_across_sentences():
    # 同一条款里既有交付期限又有真实长账期:句级 none_of 只压制交付句,
    # 不应连带否决付款句的命中(合成评估样本正是这种单条款混排形态)
    text = "乙方应在30日内完成交付。甲方应在收到发票后90日内付款。"
    assert "R-PATTERN-PAYMENT-CYCLE" in _hits(text)


def test_proximity_windows_do_not_stitch_across_sentences():
    # 修复前: .{0,N} + DOTALL 可跨句缝合「…违约金。…合同总额…45%…」造成误报
    text = "乙方逾期交货的，应支付违约金。第二期合同总额为项目预算的45%，由甲方分期支付。"
    assert "R-PATTERN-PENALTY-RATE-TOTAL" not in _hits(text)


def test_enforcement_costs_borne_by_each_party_not_flagged():
    # 「诉讼费/律师费各自承担」是中性约定,不属于维权费用转嫁
    assert "R-PATTERN-BROAD-ENFORCEMENT-COSTS" not in _hits("诉讼费用及律师费由双方各自承担。")
    assert "R-PATTERN-BROAD-ENFORCEMENT-COSTS" in _hits("违约方应承担守约方的合理维权费用和律师费。")


def test_bilateral_termination_restriction_not_flagged():
    # 「任何一方不得擅自解除」是双向平衡条款,不构成对我方的单方限制
    assert "R-PATTERN-NO-TERMINATION" not in _hits("未经对方书面同意，任何一方不得擅自解除本合同。")
    assert "R-PATTERN-NO-TERMINATION" in _hits("合同期限内乙方不得单方解除本合同。")


def test_presence_keywords_are_case_insensitive_after_normalization():
    # 正文以「Confidential」大写形态表达保密义务,不应误报缺失保密条款
    text = "各方应妥善保管 Confidential Information，未经许可不得对外提供。"
    assert "R-PRESENCE-CONFIDENTIAL" not in _hits(text, contract_type="technical_service")


def test_threshold_undetermined_downgrades_risk_and_marks_metadata():
    # 命中付款周期模式但提取不到天数(日期形态)时:仍报出,但降一级并带待确认标记
    engine = RuleEngine(_RULES)
    text = "付款期限：2026年3月31日前。"
    findings = engine.run(text, split_clauses(text))
    finding = next(f for f in findings if f.evidence.rule_id == "R-PATTERN-PAYMENT-CYCLE")
    assert finding.risk_level == RiskLevel.LOW  # medium 降一级
    assert finding.metadata.get("threshold_undetermined") is True
    assert "人工确认" in finding.detail


# --------------------------------------------------------------------------- #
# 规则 schema v2: near 无序邻近 / severity_by_value 数值分档
# --------------------------------------------------------------------------- #
def test_near_unordered_matches_any_term_order():
    # PENALTY-RATE-TOTAL 已迁移到 near unordered:三个词项任意顺序、同句内命中
    assert "R-PATTERN-PENALTY-RATE-TOTAL" in _hits("违约方应支付合同总额50%的违约金。")
    assert "R-PATTERN-PENALTY-RATE-TOTAL" in _hits("按合同总金额的35%向守约方支付违约金。")
    # 逆序表述(比例在前、违约金居中、基数在后)也应命中
    assert "R-PATTERN-PENALTY-RATE-TOTAL" in _hits("违约金按50%计收，基数为合同总额。")


def test_severity_by_value_escalates_extreme_ratio():
    engine = RuleEngine(_RULES)

    def level(text: str) -> RiskLevel:
        findings = engine.run(text, split_clauses(text))
        return next(
            f.risk_level
            for f in findings
            if f.evidence.rule_id == "R-PATTERN-PENALTY-RATE-TOTAL"
        )

    # 30%-100%:保持规则默认 medium;>100%:分档升为 high
    assert level("违约方应支付合同总额50%的违约金。") == RiskLevel.MEDIUM
    assert level("违约方应支付合同总额200%的违约金。") == RiskLevel.HIGH


def test_near_rejects_invalid_term_counts():
    from app.rule_engine import _near_patterns

    with pytest.raises(ValueError, match="至少需要两个"):
        _near_patterns({"terms": ["单词"]}, "R-TEST")
    with pytest.raises(ValueError, match="最多支持"):
        _near_patterns({"terms": ["a", "b", "c", "d", "e"]}, "R-TEST")
    # 有序模式只生成一条;无序 3 词项生成 6 条排列
    assert len(_near_patterns({"terms": ["a", "b"]}, "R-TEST")) == 1
    assert len(_near_patterns({"terms": ["a", "b", "c"], "unordered": True}, "R-TEST")) == 6
