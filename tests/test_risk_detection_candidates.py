"""Synthetic regressions for multiple risks within one contract clause."""
from __future__ import annotations

import pytest

from app.models import Clause, ReviewPerspective, RiskLevel
from app.rule_engine import RuleEngine


@pytest.fixture
def engine():
    return RuleEngine("rules/general_commercial")


def findings_for(engine, text, rule_id, perspective=ReviewPerspective.NEUTRAL):
    findings = engine.run(
        text, [Clause(id="c-001", index=0, text=text)],
        review_perspective=perspective,
    )
    return [item for item in findings if item.evidence.rule_id == rule_id]


@pytest.mark.parametrize("safe_days", [30, 60])
def test_safe_payment_before_long_payment_does_not_hide_risk(engine, safe_days):
    text = f"第一期收到发票后{safe_days}日内付款。第二期验收后120日内付款。"
    findings = findings_for(engine, text, "R-PATTERN-PAYMENT-CYCLE")
    assert len(findings) == 1
    assert findings[0].metadata["threshold_value"] == 120
    assert "120日" in findings[0].evidence.quote
    assert f"{safe_days}日" not in findings[0].evidence.quote


def test_safe_match_in_one_pattern_does_not_hide_risk_in_another(engine):
    text = "第一期收到发票后30日内付款。第二期付款周期为120天。"
    findings = findings_for(engine, text, "R-PATTERN-PAYMENT-CYCLE")
    assert len(findings) == 1
    assert findings[0].metadata["threshold_value"] == 120


@pytest.mark.parametrize("rates", [(35, 150), (150, 35)])
def test_multiple_penalties_keep_highest_severity_without_double_counting(engine, rates):
    text = f"迟延交付应支付合同总额{rates[0]}%的违约金。拒绝履约应支付合同总额{rates[1]}%的违约金。"
    findings = findings_for(engine, text, "R-PATTERN-PENALTY-RATE-TOTAL")
    assert len(findings) == 1
    assert findings[0].risk_level == RiskLevel.HIGH
    assert findings[0].metadata["threshold_value"] == 150
    assert "150%" in findings[0].evidence.quote


def test_low_daily_rate_before_high_daily_rate_does_not_hide_risk(engine):
    text = "逾期付款应按每日0.01%支付违约金。逾期交付应按每日0.5%支付违约金。"
    findings = findings_for(engine, text, "R-PATTERN-PENALTY-RATE-DAILY")
    assert len(findings) == 1
    assert findings[0].metadata["threshold_value"] == 0.5


@pytest.mark.parametrize("perspective", [ReviewPerspective.PARTY_A, ReviewPerspective.PARTY_B])
def test_right_granted_to_self_does_not_hide_later_counterparty_right(engine, perspective):
    self_party, other_party = ("甲方", "乙方") if perspective == ReviewPerspective.PARTY_A else ("乙方", "甲方")
    text = f"{self_party}有权单方调整服务范围。{other_party}有权单方调整服务范围。"
    findings = findings_for(engine, text, "R-PATTERN-UNILATERAL-CHANGE", perspective)
    assert len(findings) == 1
    assert findings[0].metadata["impacted_side"] == "self"
    # The rule match may omit the actor; its offsets must point to the right sentence.
    assert findings[0].metadata["match_start"] >= text.index(other_party)


@pytest.mark.parametrize("perspective,party", [(ReviewPerspective.PARTY_A, "甲方"), (ReviewPerspective.PARTY_B, "乙方")])
def test_unrelated_obligation_does_not_turn_own_right_into_unfavorable_risk(engine, perspective, party):
    text = f"{party}有权单方调整服务范围。{party}应妥善保存验收记录。"
    assert findings_for(engine, text, "R-PATTERN-UNILATERAL-CHANGE", perspective) == []


def test_multiple_safe_payments_do_not_produce_a_threshold_finding(engine):
    text = "第一期收到发票后30日内付款。第二期验收后60日内付款。"
    assert findings_for(engine, text, "R-PATTERN-PAYMENT-CYCLE") == []


def test_later_fullwidth_risk_preserves_original_evidence_offsets(engine):
    text = "第一期收到发票后30日内付款。第二期验收后１２０日内付款。"
    findings = findings_for(engine, text, "R-PATTERN-PAYMENT-CYCLE")
    assert len(findings) == 1
    finding = findings[0]
    assert finding.metadata["threshold_value"] == 120
    assert "１２０日" in finding.evidence.quote
    assert text[finding.metadata["match_start"]:finding.metadata["match_end"]] == finding.evidence.quote


@pytest.mark.parametrize("rate", ["万分之五", "百分之零点零五", "0.05%"])
def test_daily_fraction_does_not_reuse_a_total_penalty_percentage(engine, rate):
    text = f"违约金金额为应补偿金额的20%，并按每日{rate}加收滞纳金。"
    assert findings_for(engine, text, "R-PATTERN-PENALTY-RATE-DAILY") == []


def test_high_daily_fraction_reports_the_daily_value_and_complete_quote(engine):
    text = "违约金金额为应补偿金额的20%，并按每日千分之一加收滞纳金。"
    findings = findings_for(engine, text, "R-PATTERN-PENALTY-RATE-DAILY")
    assert len(findings) == 1
    assert findings[0].metadata["threshold_value"] == pytest.approx(0.1)
    assert "千分之一" in findings[0].evidence.quote
