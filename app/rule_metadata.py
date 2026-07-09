"""Presentation-oriented metadata helpers for runtime rules."""
from __future__ import annotations

import re

from app.contract_taxonomy import CONTRACT_TYPE_CODES


def rule_display_language(rule: dict) -> str:
    """规则库界面的语言分组,以业务名称为准。"""
    return "zh" if re.search(r"[\u4e00-\u9fff]", str(rule.get("name", ""))) else "en"


def rule_display_id(rule: dict, language: str | None = None) -> str:
    """生成前端可见规则标识,内部 id 仍用于 API、审计和评估。"""
    rule_id = str(rule.get("id", ""))
    name = str(rule.get("name", ""))
    if (language or rule_display_language(rule)) == "zh":
        display_id = re.sub(r"[^\u4e00-\u9fffA-Za-z0-9]+", "", name or rule_id).strip()
        return display_id or name or rule_id
    return re.sub(r"^R-", "", rule_id or name)


def applicable_contract_types(rule: dict) -> list[str]:
    """返回规则实际适用的合同类型,供规则库按合同类型分类展示。"""
    scopes = [str(item) for item in (rule.get("contract_types") or [])]
    excludes = {str(item) for item in (rule.get("exclude_contract_types") or [])}
    if scopes:
        return [item for item in scopes if item not in excludes]
    return [item for item in CONTRACT_TYPE_CODES if item not in excludes]
