"""Synthetic rule regressions: complete values and adjacent obligations."""
from __future__ import annotations

import pytest

from app.models import Clause, RiskLevel
from app.rule_engine import RuleEngine
from app.text_normalize import parse_cn_number, parse_duration_days


@pytest.fixture
def engine():
    return RuleEngine("rules/general_commercial")


def hits(engine, text, rule_id):
    return [f for f in engine.run(text, [Clause(id="c-1", index=0, text=text)])
            if f.evidence.rule_id == rule_id]


@pytest.mark.parametrize("rate,value,level", [
    ("百分之五十", 50, RiskLevel.MEDIUM),
    ("百分之一百五十", 150, RiskLevel.HIGH),
    ("百分之５０", 50, RiskLevel.MEDIUM),
    ("五成", 50, RiskLevel.MEDIUM),
])
@pytest.mark.parametrize("template", [
    "违约金为合同总额的{}。", "违约方应支付合同总额{}的违约金。",
    "违约金上限为合同总额的{}。",
])
def test_total_penalty_consumes_complete_value(engine, rate, value, level, template):
    text = template.format(rate)
    finding, = hits(engine, text, "R-PATTERN-PENALTY-RATE-TOTAL")
    assert finding.metadata["threshold_value"] == value
    assert finding.risk_level == level
    assert rate in finding.evidence.quote
    assert text[finding.metadata["match_start"]:finding.metadata["match_end"]] == finding.evidence.quote


@pytest.mark.parametrize("rate", ["百分之二十", "百分之三十", "百分之三十点零", "三成"])
def test_safe_chinese_total_penalty_is_not_reported_as_undetermined(engine, rate):
    assert hits(engine, f"违约金为合同总额的{rate}。", "R-PATTERN-PENALTY-RATE-TOTAL") == []


@pytest.mark.parametrize("first,last", [(30, 120), (120, 30), (90, 120)])
def test_adjacent_payment_obligations_keep_the_longest_period(engine, first, last):
    text = f"收到发票后{first}日内支付首期款，验收后{last}日内支付尾款。"
    finding, = hits(engine, text, "R-PATTERN-PAYMENT-CYCLE")
    assert finding.metadata["threshold_value"] == max(first, last)
    assert f"{max(first, last)}日" in finding.evidence.quote
    assert f"{min(first, last)}日" not in finding.evidence.quote


@pytest.mark.parametrize("duration,value", [
    ("90工作日", 90), ("90个工作日", 90), ("90自然日", 90),
    ("90个自然日", 90), ("90.5日", 90.5), ("九十点五天", 90.5),
    ("一二〇日", 120), ("９０．５日", 90.5),
])
def test_payment_duration_variants(engine, duration, value):
    text = f"甲方应在收到发票后{duration}内支付合同价款。"
    finding, = hits(engine, text, "R-PATTERN-PAYMENT-CYCLE")
    assert finding.metadata["threshold_value"] == value
    assert duration in finding.evidence.quote


@pytest.mark.parametrize("text,value", [
    ("0.5日", 0.5), ("90.5日", 90.5), ("九十点五天", 90.5),
    ("90工作日", 90), ("90个自然日", 90), ("一二〇日", 120),
    ("2026年10月2日", None), ("2026年10月 2日", None),
])
def test_duration_parser_reads_whole_numbers_and_ignores_dates(text, value):
    assert parse_duration_days(text) == value


@pytest.mark.parametrize("text,value", [("一二〇", 120), ("二〇二六", 2026), ("九十", 90)])
def test_chinese_digit_sequence_does_not_drop_leading_digits(text, value):
    assert parse_cn_number(text) == value


def test_payment_anchor_can_include_punctuation(engine):
    finding, = hits(engine, "收到发票后，甲方应在90日内支付合同价款。", "R-PATTERN-PAYMENT-CYCLE")
    assert finding.metadata["threshold_value"] == 90


@pytest.mark.parametrize("prefix", ["乙方在90日内完成交付", "收到通知后90日内完成整改"])
def test_delivery_exclusion_does_not_suppress_adjacent_payment(engine, prefix):
    text = f"{prefix}，验收后120日内支付合同价款。"
    finding, = hits(engine, text, "R-PATTERN-PAYMENT-CYCLE")
    assert finding.metadata["threshold_value"] == 120
    assert "完成" not in finding.evidence.quote


@pytest.mark.parametrize("rates", [("20%", "150%"), ("百分之二十", "百分之一百五十")])
def test_overlapping_penalty_candidates_keep_later_high_risk(engine, rates):
    text = f"违约金为合同总额的{rates[0]}，逾期交付另按合同总额的{rates[1]}支付违约金。"
    finding, = hits(engine, text, "R-PATTERN-PENALTY-RATE-TOTAL")
    assert finding.metadata["threshold_value"] == 150
    assert finding.risk_level == RiskLevel.HIGH
    assert rates[1] in finding.evidence.quote
