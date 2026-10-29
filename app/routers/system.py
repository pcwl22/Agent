"""System health, security, and audit routes."""

from __future__ import annotations

from threading import RLock
import time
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
_readiness_cache_lock = RLock()
_readiness_cache: dict[tuple[int, tuple[str, ...]], tuple[float, ReadinessResponse]] = {}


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
def readiness(response: Response, root_store: Any = Depends(get_store)) -> ReadinessResponse:
    snapshot = _cached_readiness(root_store)
    if snapshot.status != "ok":
        response.status_code = 503
    return snapshot


def _cached_readiness(root_store: Any) -> ReadinessResponse:
    tenant_ids = tuple(_readiness_tenant_ids())
    cache_key = (id(root_store), tenant_ids)
    now = time.monotonic()
    ttl = max(0, int(settings.readiness_cache_seconds))
    if ttl:
        with _readiness_cache_lock:
            cached = _readiness_cache.get(cache_key)
            if cached is not None and cached[0] > now:
                return cached[1]
    snapshot = _build_readiness(root_store, tenant_ids)
    if ttl:
        with _readiness_cache_lock:
            _readiness_cache[cache_key] = (now + ttl, snapshot)
            if len(_readiness_cache) > 16:
                oldest = min(_readiness_cache, key=lambda key: _readiness_cache[key][0])
                _readiness_cache.pop(oldest, None)
    return snapshot


def _build_readiness(root_store: Any, tenant_ids: tuple[str, ...]) -> ReadinessResponse:
    """Check rule readiness for configured authenticated tenants without writes."""
    ready = 0
    rule_counts: list[int] = []
    checks = {
        "database": "ok",
        "llm_provider": "disabled",
        "disk_space": "ok",
    }

    # 数据库连接检查
    if settings.database_url:
        try:
            # A read-only query exercises acquisition and connectivity, even
            # when the pool object and cached rule engine are still present.
            probe = getattr(root_store.views.rules, "get_rule_runtime_revision", None)
            if callable(probe):
                probe()
                checks["database"] = "ok"
            else:
                checks["database"] = "unavailable"
        except Exception:  # noqa: BLE001
            checks["database"] = "error"
    else:
        checks["database"] = "local_json_mode"

    # LLM 可达性检查
    if settings.effective_llm_api_key:
        try:
            # 只检查配置有效性,不实际调用 API (避免探活时产生费用)
            if settings.effective_llm_base_url and settings.effective_llm_model:
                checks["llm_provider"] = "configured"
            else:
                checks["llm_provider"] = "misconfigured"
        except Exception:  # noqa: BLE001
            checks["llm_provider"] = "error"

    # 磁盘空间检查
    try:
        import shutil
        stat = shutil.disk_usage(settings.report_store_dir)
        free_gb = stat.free / (1024 ** 3)
        if free_gb < 0.1:  # 少于 100MB 严重
            checks["disk_space"] = "critical"
        elif free_gb < 1.0:  # 少于 1GB 告警
            checks["disk_space"] = f"low_{free_gb:.1f}gb"
    except Exception:  # noqa: BLE001
        checks["disk_space"] = "unknown"

    # 租户规则就绪检查
    for tenant_id in tenant_ids:
        if checks["database"] in {"unavailable", "error"}:
            rule_counts.append(0)
            continue
        for_tenant = getattr(root_store, "for_tenant", None)
        if tenant_id != "default" and not callable(for_tenant):
            rule_counts.append(0)
            continue
        tenant_store = None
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
        finally:
            if tenant_store is not None and tenant_store is not root_store:
                close = getattr(tenant_store, "close", None)
                if callable(close):
                    close()
        rules = agent.rule_engine.list_rules()
        rule_counts.append(len(rules))
        if any(rule.get("enabled", True) for rule in rules):
            ready += 1

    rules_ready = ready == len(tenant_ids)
    overall_ok = (
        rules_ready
        and checks["database"] in ("ok", "local_json_mode")
        and checks["disk_space"] not in ("critical", "unknown")
        and checks["llm_provider"] not in ("misconfigured", "error")
    )

    return ReadinessResponse(
        status="ok" if overall_ok else "degraded",
        llm_enabled=(
            bool(settings.effective_llm_api_key)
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
        checks=checks,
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
            bool(settings.effective_llm_api_key)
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
            bool(settings.effective_llm_api_key)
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
            else "local_single_tenant_only"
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
    if not hasattr(store.views.audit, "list_audit_logs"):
        return []
    return store.views.audit.list_audit_logs(limit=limit)
