"""
规则匹配改进的回归测试 —— 把每个漏检/误报修复固化下来。

这些用例全部基于 `tests/fixtures/contracts/real/` 25 份真实合同暴露的问题(见 eval/diagnose_rules.py):
中文数字/全角漏检、日费率阈值错误、当事人称谓写死、presence 误报、
上下文盲区误报、合同类型误判、CUAD 英文规则在中文合同上空转。

纯规则引擎 + 文本解析,不依赖 LLM / 数据库,可离线快速回归。
"""
from __future__ import annotations

from app.agent import _infer_contract_type
from app.parser import split_clauses
from app.rule_engine import RuleEngine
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
    # 「2027年6月30日」不应被读成 2027 天;直接挂在天/日上的数才算
    assert parse_duration_days(normalize_for_match("验收合格后90日内支付")) == 90
    assert parse_duration_days(normalize_for_match("2027年6月30日前完成交付")) == 30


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
        code, _ = _infer_contract_type(filename, "")
        assert code == expected, f"{filename} -> {code}, 期望 {expected}"


def test_confidentiality_clause_does_not_misclassify_as_nda():
    # 含保密条款的软件服务合同不应因「商业秘密」被误判为保密协议
    text = "乙方向甲方提供软件订阅服务与系统维护。双方对商业秘密承担保密义务。"
    code, _ = _infer_contract_type("软件订阅服务协议.txt", text)
    assert code == "technical_service"


# --------------------------------------------------------------------------- #
# 建议7:CUAD 英文规则仅在 cuad 类型挂载
# --------------------------------------------------------------------------- #
def test_cuad_rules_do_not_fire_on_chinese_contract():
    text = "本协议是一份 agreement,由甲方与乙方签订。"
    chinese_hits = _hits(text, contract_type="technical_service")
    assert not any(rid.startswith("R-CUAD") for rid in chinese_hits)


def test_cuad_rules_fire_under_cuad_contract_type():
    text = "This Agreement is governed by the laws of New York."
    cuad_hits = _hits(text, contract_type="cuad")
    assert "R-CUAD-GOVERNING-LAW" in cuad_hits


# --------------------------------------------------------------------------- #
# 建议8:付款周期不误报交付日期
# --------------------------------------------------------------------------- #
def test_payment_cycle_does_not_flag_delivery_date():
    # 「交付期限:2027年6月30日前完成交付」是交付日期,不是>60天账期,不应命中
    text = "交付期限:2027年6月30日前完成交付。"
    assert "R-PATTERN-PAYMENT-CYCLE" not in _hits(text)


def test_payment_cycle_flags_long_real_payment_term():
    assert "R-PATTERN-PAYMENT-CYCLE" in _hits("甲方应在收到发票后90日内付款。")
