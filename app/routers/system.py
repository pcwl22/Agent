"""System health, security, and audit routes."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query, Response

from app.api_helpers import store_name
from app.auth import ActorContext, require_api_key, require_scopes
from app.config import settings
from app.contract_taxonomy import contract_type_options
from app.dependencies import (
    get_agent,
    get_agent_for_tenant,
    get_store,
    get_tenant_agent,
    get_tenant_store,
)
from app.models import AuditLogEntry
from app.schemas import (
    ContractTypeOption,
    HealthResponse,
    LivenessResponse,
    ReadinessResponse,
    SecurityPolicyResponse,
)
from app.services import rules as rule_service
from app.services.exceptions import ConflictError

router = APIRouter()


@router.get("/health/live", response_model=LivenessResponse)
def liveness() -> LivenessResponse:
    """Process liveness only; never touches storage, rules, or external LLMs."""
    return LivenessResponse()


def _readiness_tenant_ids() -> list[str]:
    tenant_ids = {item.tenant_id for item in settings.api_credentials}
    tenant_ids.update(item.tenant_id for item in settings.users)
    tenant_ids.update(settings.worker_tenants)
    return sorted(tenant_ids or {"default"})


@router.get("/health/ready", response_model=ReadinessResponse)
def readiness(
    response: Response,
    root_store: Any = Depends(get_store),
) -> ReadinessResponse:
    """Check rule readiness for configured authenticated tenants without writes."""
    tenant_ids = _readiness_tenant_ids()
    ready = 0
    rule_counts: list[int] = []
    for tenant_id in tenant_ids:
        for_tenant = getattr(root_store, "for_tenant", None)
        if tenant_id != "default" and not callable(for_tenant):
            rule_counts.append(0)
            continue
        try:
            tenant_store = for_tenant(tenant_id) if callable(for_tenant) else root_store
            agent = get_agent_for_tenant(tenant_id)
            rule_service.sync_rule_state(
                agent,
                tenant_store,
                allow_initialize=False,
            )
        except Exception:  # noqa: BLE001 - readiness must report 503, never leak backend errors
            rule_counts.append(0)
            continue
        rules = agent.rule_engine.list_rules()
        rule_counts.append(len(rules))
        if any(rule.get("enabled", True) for rule in rules):
            ready += 1
    rules_ready = ready == len(tenant_ids)
    if not rules_ready:
        response.status_code = 503
    return ReadinessResponse(
        status="ok" if rules_ready else "degraded",
        llm_enabled=(
            bool(settings.deepseek_api_key)
            and any(
                settings.llm_policy_for_tenant(tenant_id) == "allow_raw"
                for tenant_id in tenant_ids
            )
        ),
        auth_enabled=bool(
            settings.users or settings.app_api_key or settings.api_credentials
        ),
        persistent_store=store_name(root_store),
        iteration_auto_promote_enabled=settings.iteration_auto_promote_enabled,
        max_upload_mb=settings.max_upload_mb,
        rule_count=min(rule_counts, default=0),
        rules_ready=rules_ready,
        checked_tenants=len(tenant_ids),
        ready_tenants=ready,
    )


@router.get("/health", response_model=HealthResponse)
def health(
    store: Any = Depends(get_store),
    agent: Any = Depends(get_agent),
) -> HealthResponse:
    """Report infrastructure and default-tenant contract-review readiness.

    /health 无认证(供 LB/K8s 探活),因此必须保持轻量且只读:
    - allow_initialize=False:未初始化的规则状态不会因探活被写库;
    - revision 未变化时 sync 走短路,单次轻量 SELECT 即返回。
    """
    try:
        rule_service.sync_rule_state(agent, store, allow_initialize=False)
    except ConflictError:
        rule_count = 0
        rules_ready = False
    else:
        runtime_rules = agent.rule_engine.list_rules()
        rule_count = len(runtime_rules)
        rules_ready = any(rule.get("enabled", True) for rule in runtime_rules)
    return HealthResponse(
        status="ok" if rules_ready else "degraded",
        llm_enabled=(
            bool(settings.deepseek_api_key)
            and settings.llm_policy_for_tenant("default") == "allow_raw"
        ),
        auth_enabled=bool(
            settings.users or settings.app_api_key or settings.api_credentials
        ),
        persistent_store=store_name(store),
        iteration_auto_promote_enabled=settings.iteration_auto_promote_enabled,
        max_upload_mb=settings.max_upload_mb,
        rule_count=rule_count,
        rules_ready=rules_ready,
    )


@router.get("/tenant-status", response_model=HealthResponse)
def tenant_status(
    actor: ActorContext = Depends(require_api_key),
    store: Any = Depends(get_tenant_store),
    agent: Any = Depends(get_tenant_agent),
) -> HealthResponse:
    """Report rule and LLM readiness for the authenticated tenant."""
    try:
        rule_service.sync_rule_state(agent, store, allow_initialize=False)
    except ConflictError:
        rule_count = 0
        rules_ready = False
    else:
        runtime_rules = agent.rule_engine.list_rules()
        rule_count = len(runtime_rules)
        rules_ready = any(rule.get("enabled", True) for rule in runtime_rules)
    return HealthResponse(
        status="ok" if rules_ready else "degraded",
        llm_enabled=(
            bool(settings.deepseek_api_key)
            and settings.llm_policy_for_tenant(actor.tenant_id) == "allow_raw"
        ),
        auth_enabled=bool(
            settings.users or settings.app_api_key or settings.api_credentials
        ),
        persistent_store=store_name(store),
        iteration_auto_promote_enabled=settings.iteration_auto_promote_enabled,
        max_upload_mb=settings.max_upload_mb,
        rule_count=rule_count,
        rules_ready=rules_ready,
    )


@router.get(
    "/contract-types",
    response_model=list[ContractTypeOption],
    dependencies=[Depends(require_api_key)],
)
def list_contract_types() -> list[ContractTypeOption]:
    """返回后端合同类型 taxonomy,供前端筛选和规则测试复用。"""
    return [
        ContractTypeOption(**item) for item in contract_type_options(include_all=True)
    ]


@router.get("/security/policy", response_model=SecurityPolicyResponse)
def security_policy(
    actor: ActorContext = Depends(require_api_key),
) -> SecurityPolicyResponse:
    """返回当前企业试点安全策略状态。"""
    return SecurityPolicyResponse(
        auth_enabled=bool(
            settings.users or settings.app_api_key or settings.api_credentials
        ),
        tenant_isolation=(
            "postgresql_rls_from_actor_context"
            if settings.database_url
            else "local_single_tenant_legacy"
        ),
        data_redaction="report_export_and_logs_should_use_redacted_text",
        retention_policy="local_reports_retained_until_operator_deletes",
        audit_logging=(
            "tenant_hash_chain_append_only"
            if settings.database_url
            else "best_effort_local_audit"
        ),
        external_llm_processing=settings.llm_policy_for_tenant(actor.tenant_id),
    )


@router.get(
    "/audit-logs",
    response_model=list[AuditLogEntry],
    dependencies=[
        Depends(require_api_key),
        Depends(require_scopes("audit:read")),
    ],
)
def list_audit_logs(
    limit: int = Query(default=50, ge=1, le=500),
    store: Any = Depends(get_tenant_store),
) -> list[AuditLogEntry]:
    """查看最近审计日志。"""
    if not hasattr(store, "list_audit_logs"):
        return []
    return store.list_audit_logs(limit=limit)
