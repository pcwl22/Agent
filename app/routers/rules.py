"""Rule management routes."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException

from app.api_helpers import audit
from app.auth import require_api_key
from app.contract_taxonomy import CONTRACT_TYPE_CODES, infer_contract_type
from app.dependencies import get_agent, get_store
from app.models import Finding
from app.schemas import RuleListItem, RuleTestRequest, RuleUpdate, RuleVersionSaveRequest

router = APIRouter(dependencies=[Depends(require_api_key)])


@router.get("/rules", response_model=list[RuleListItem])
def list_rules(agent: Any = Depends(get_agent)) -> list[RuleListItem]:
    """查看当前运行时规则库。"""
    return [RuleListItem(**item) for item in agent.rule_engine.list_rules()]


@router.patch("/rules/{rule_id}", response_model=RuleListItem)
def update_rule(
    rule_id: str,
    body: RuleUpdate,
    agent: Any = Depends(get_agent),
    store: Any = Depends(get_store),
) -> RuleListItem:
    """运行时启停或编辑规则。当前版本不写回 YAML。"""
    updates: dict[str, Any] = body.model_dump(exclude_unset=True)
    updated = agent.rule_engine.update_rule(rule_id, updates)
    if updated is None:
        raise HTTPException(status_code=404, detail="规则不存在")
    audit("rule.update", "rule", rule_id, updates, store=store)
    return RuleListItem(**updated)


@router.delete("/rules/{rule_id}")
def delete_rule(
    rule_id: str,
    agent: Any = Depends(get_agent),
    store: Any = Depends(get_store),
) -> dict:
    """删除一条运行时规则。当前版本不写回 YAML。"""
    deleted = agent.rule_engine.delete_rule(rule_id)
    if deleted is None:
        raise HTTPException(status_code=404, detail="规则不存在")
    audit("rule.delete", "rule", rule_id, deleted, store=store)
    return {"status": "deleted", "rule_id": rule_id}


@router.post("/rules/versions")
def save_rule_version(
    body: RuleVersionSaveRequest,
    agent: Any = Depends(get_agent),
    store: Any = Depends(get_store),
) -> dict:
    """保存当前运行时规则为可回滚版本。"""
    version = agent.rule_engine.save_version(body.message)
    audit("rule.version.save", "rule_version", version["version_id"], version, store=store)
    return version


@router.get("/rules/versions")
def list_rule_versions(agent: Any = Depends(get_agent)) -> list[dict]:
    """查看已保存的规则版本。"""
    return agent.rule_engine.list_versions()


@router.get("/rules/versions/latest-diff")
def latest_rule_version_diff(agent: Any = Depends(get_agent)) -> dict:
    """比较最新规则版本与上一规则版本的差异。"""
    return agent.rule_engine.latest_version_diff()


@router.delete("/rules/versions/{version_id}")
def delete_rule_version(
    version_id: str,
    agent: Any = Depends(get_agent),
    store: Any = Depends(get_store),
) -> dict:
    """删除一个已保存的规则版本快照。"""
    deleted = agent.rule_engine.delete_version(version_id)
    if deleted is None:
        raise HTTPException(status_code=404, detail="规则版本不存在")
    audit("rule.version.delete", "rule_version", version_id, deleted, store=store)
    return {"status": "deleted", "version_id": version_id}


@router.post("/rules/versions/{version_id}/rollback")
def rollback_rule_version(
    version_id: str,
    agent: Any = Depends(get_agent),
    store: Any = Depends(get_store),
) -> dict:
    """回滚运行时规则到指定版本。"""
    result = agent.rule_engine.rollback_version(version_id)
    if result is None:
        raise HTTPException(status_code=404, detail="规则版本不存在")
    audit("rule.version.rollback", "rule_version", version_id, result, store=store)
    return result


@router.post("/rules/test", response_model=list[Finding])
def test_rules(
    body: RuleTestRequest,
    agent: Any = Depends(get_agent),
    store: Any = Depends(get_store),
) -> list[Finding]:
    """用当前规则配置测试一段合同文本。"""
    if not body.text.strip():
        raise HTTPException(status_code=400, detail="测试文本为空")
    contract_type = body.contract_type or ""
    if contract_type in ("", "auto"):
        contract_type, _ = infer_contract_type("测试文本", body.text)
    elif contract_type == "all":
        contract_type = "general_commercial"
    elif contract_type not in CONTRACT_TYPE_CODES:
        raise HTTPException(status_code=400, detail="未知合同类型")
    findings = agent.rule_engine.test_text(
        body.text,
        contract_type=contract_type,
        review_perspective=body.review_perspective,
    )
    audit(
        "rule.test",
        "rule",
        "runtime",
        {
            "text_length": len(body.text),
            "contract_type": contract_type,
            "review_perspective": body.review_perspective.value,
            "findings": len(findings),
        },
        store=store,
    )
    return findings
