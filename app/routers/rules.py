"""Rule management routes."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query

from app.auth import ActorContext, require_api_key, require_roles, require_scopes
from app.dependencies import get_tenant_agent, get_tenant_store
from app.models import Finding
from app.postgres_store import AuditWriteError
from app.schemas import CursorPage, RuleListItem, RuleTestRequest, RuleUpdate, RuleVersionSaveRequest
from app.services import rules as rule_service
from app.services.exceptions import ConflictError, NotFoundError, ValidationError

router = APIRouter(dependencies=[Depends(require_api_key)])


@router.get(
    "/rules",
    response_model=list[RuleListItem],
    dependencies=[Depends(require_scopes("rules:read"))],
)
def list_rules(
    agent: Any = Depends(get_tenant_agent),
    store: Any = Depends(get_tenant_store),
) -> list[RuleListItem]:
    """查看当前运行时规则库。"""
    try:
        return rule_service.list_rules(agent, store)
    except ConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.patch(
    "/rules/{rule_id}",
    response_model=RuleListItem,
    dependencies=[Depends(require_scopes("rules:break_glass"))],
)
def update_rule(
    rule_id: str,
    body: RuleUpdate,
    actor_context: ActorContext = Depends(require_roles("system_admin")),
    agent: Any = Depends(get_tenant_agent),
    store: Any = Depends(get_tenant_store),
) -> RuleListItem:
    """运行时启停或编辑规则。当前版本不写回 YAML。"""
    try:
        return rule_service.update_rule(rule_id, body, agent, store, actor=actor_context)
    except ValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except NotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except AuditWriteError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.delete(
    "/rules/{rule_id}",
    dependencies=[Depends(require_scopes("rules:break_glass"))],
)
def delete_rule(
    rule_id: str,
    actor_context: ActorContext = Depends(require_roles("system_admin")),
    agent: Any = Depends(get_tenant_agent),
    store: Any = Depends(get_tenant_store),
) -> dict:
    """删除一条运行时规则。当前版本不写回 YAML。"""
    try:
        return rule_service.delete_rule(rule_id, agent, store, actor=actor_context)
    except NotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except AuditWriteError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.post(
    "/rules/versions",
    dependencies=[Depends(require_scopes("rules:version:write"))],
)
def save_rule_version(
    body: RuleVersionSaveRequest,
    actor_context: ActorContext = Depends(require_roles("system_admin")),
    agent: Any = Depends(get_tenant_agent),
    store: Any = Depends(get_tenant_store),
) -> dict:
    """保存当前运行时规则为可回滚版本。"""
    try:
        return rule_service.save_rule_version(body.message, agent, store, actor=actor_context)
    except ConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except AuditWriteError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.get(
    "/rules/versions",
    dependencies=[Depends(require_scopes("rules:read"))],
)
def list_rule_versions(
    limit: int = Query(default=50, ge=1, le=200),
    cursor: str | None = Query(default=None),
    agent: Any = Depends(get_tenant_agent),
    store: Any = Depends(get_tenant_store),
) -> CursorPage[dict]:
    """查看已保存的规则版本。"""
    try:
        page = rule_service.list_rule_versions_page(agent, store, limit=limit, cursor=cursor)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return CursorPage[dict](**page)


@router.get(
    "/rules/versions/latest-diff",
    dependencies=[Depends(require_scopes("rules:read"))],
)
def latest_rule_version_diff(
    agent: Any = Depends(get_tenant_agent),
    store: Any = Depends(get_tenant_store),
) -> dict:
    """比较最新规则版本与上一规则版本的差异。"""
    return rule_service.latest_rule_version_diff(agent, store)


@router.delete(
    "/rules/versions/{version_id}",
    dependencies=[Depends(require_scopes("rules:break_glass"))],
)
def delete_rule_version(
    version_id: str,
    actor_context: ActorContext = Depends(require_roles("system_admin")),
    agent: Any = Depends(get_tenant_agent),
    store: Any = Depends(get_tenant_store),
) -> dict:
    """删除一个已保存的规则版本快照。"""
    try:
        return rule_service.delete_rule_version(
            version_id,
            agent,
            store,
            actor=actor_context,
        )
    except NotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except AuditWriteError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.post(
    "/rules/versions/{version_id}/rollback",
    dependencies=[Depends(require_scopes("rules:break_glass"))],
)
def rollback_rule_version(
    version_id: str,
    actor_context: ActorContext = Depends(require_roles("system_admin")),
    agent: Any = Depends(get_tenant_agent),
    store: Any = Depends(get_tenant_store),
) -> dict:
    """回滚运行时规则到指定版本。"""
    try:
        return rule_service.rollback_rule_version(
            version_id,
            agent,
            store,
            actor=actor_context,
        )
    except NotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except AuditWriteError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.post(
    "/rules/test",
    response_model=list[Finding],
    dependencies=[Depends(require_scopes("rules:test"))],
)
def test_rules(
    body: RuleTestRequest,
    agent: Any = Depends(get_tenant_agent),
    store: Any = Depends(get_tenant_store),
) -> list[Finding]:
    """用当前规则配置测试一段合同文本。"""
    try:
        return rule_service.test_rules(body, agent, store)
    except ValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except ConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
