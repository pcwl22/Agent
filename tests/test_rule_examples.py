"""规则内嵌 examples 的逐条自动回归。

每条规则可在 YAML 里声明:
    examples:
      contract_type: technical_service   # 可选,默认 general_commercial
      match:    ["应命中该规则的条款文本", ...]
      no_match: ["不应命中该规则的文本", ...]

本测试把它们展开为 per-rule 微用例:规则改动(尤其 none_of/近邻窗口)一旦
误杀正例或放行负例,当场红——这是企业评估集之外每条规则自己的防护网。
"""
from __future__ import annotations

import pytest

from app.parser import split_clauses
from app.rule_engine import RuleEngine

_RULES = "rules/general_commercial"
_ENGINE = RuleEngine(_RULES)


def _example_cases() -> list:
    cases = []
    for rule in _ENGINE.rules:
        rule_id = str(rule.get("id") or "")
        examples = rule.get("examples") or {}
        if not isinstance(examples, dict):
            raise AssertionError(f"规则 {rule_id} 的 examples 必须是映射")
        contract_type = str(examples.get("contract_type") or "general_commercial")
        for index, text in enumerate(examples.get("match") or []):
            cases.append(
                pytest.param(
                    rule_id,
                    contract_type,
                    str(text),
                    True,
                    id=f"{rule_id}-match-{index + 1}",
                )
            )
        for index, text in enumerate(examples.get("no_match") or []):
            cases.append(
                pytest.param(
                    rule_id,
                    contract_type,
                    str(text),
                    False,
                    id=f"{rule_id}-no-match-{index + 1}",
                )
            )
    return cases


@pytest.mark.parametrize(
    ("rule_id", "contract_type", "text", "expected"),
    _example_cases(),
)
def test_rule_example(rule_id: str, contract_type: str, text: str, expected: bool):
    findings = _ENGINE.run(text, split_clauses(text), contract_type=contract_type)
    hits = {f.evidence.rule_id for f in findings if f.evidence.rule_id}
    if expected:
        assert rule_id in hits, f"正例未命中: {text!r}"
    else:
        assert rule_id not in hits, f"负例被误命中: {text!r}"


def test_examples_exist_for_a_meaningful_share_of_rules():
    # 防倒退:examples 覆盖数只能增不能减(当前 26/40)。
    covered = sum(1 for rule in _ENGINE.rules if (rule.get("examples") or {}).get("match"))
    assert covered >= 26
