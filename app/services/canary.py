"""Observation-only canary orchestration for governed rule iterations."""
from __future__ import annotations

import hashlib
import json
import time
import uuid
from datetime import datetime, timezone
from typing import Any, TypedDict

from app.services.store_access import audit, audit_record
from app.auth import ActorContext
from app.contract_taxonomy import infer_contract_type
from app.ports.review import RuleEngineOwner
from app.logger import get_logger
from app.ports.views import StoreWithViews, view_for
from app.models import Finding, PipelineStatus, ReviewReport, RiskLevel, SourceType
from app.rule_engine import RuleEngine
from app.services.exceptions import ConflictError

logger = get_logger(__name__)


class CanaryError(RuntimeError):
    pass


class CanaryFinding(TypedDict):
    rule_id: str
    clause_id: str | None
    finding_type: str
    risk_level: str


class CanaryObservation(TypedDict):
    report_id: str
    routing_key_hash: str
    baseline_finding_count: int
    candidate_finding_count: int
    added_findings: list[CanaryFinding]
    removed_findings: list[CanaryFinding]
    baseline_latency_ms: float | None
    candidate_latency_ms: float
    latency_delta_ms: float | None
    regression: bool
    error_code: str | None
    detail: dict[str, bool | str]


def stable_canary_selected(
    deployment_id: str,
    routing_key: str,
    traffic_percent: float,
) -> bool:
    percent = max(0.0, min(100.0, float(traffic_percent)))
    if percent <= 0:
        return False
    if percent >= 100:
        return True
    digest = hashlib.sha256(
        f"{deployment_id}\x00{routing_key}".encode("utf-8")
    ).digest()
    bucket = int.from_bytes(digest[:8], "big") % 10_000
    return bucket < round(percent * 100)


def create_canary_deployment(
    iteration_id: str,
    *,
    traffic_percent: float,
    min_observations: int,
    max_regression_rate: float,
    max_latency_increase_ms: float,
    actor: str,
    store: StoreWithViews,
    audit_actor: ActorContext | None = None,
) -> dict[str, Any]:
    _require_store(store, "create_canary_deployment")
    run = store.views.iterations.get_iteration_run(iteration_id)
    if run is None:
        raise CanaryError("迭代不存在")
    if str(run.get("status")) not in {"evaluated", "awaiting_approval", "promoted"}:
        raise CanaryError("只有质量门禁通过或已审批的迭代可以创建 Canary")
    quality_gate = dict(dict(run.get("result") or {}).get("quality_gate") or {})
    if quality_gate.get("passed") is not True:
        raise CanaryError("迭代质量门禁未通过")
    snapshot = dict(dict(run.get("artifacts") or {}).get("candidate_snapshot") or {})
    artifact_sha256 = str(dict(run.get("result") or {}).get("artifact_sha256") or "")
    if not snapshot or not artifact_sha256 or _snapshot_digest(snapshot) != artifact_sha256:
        raise CanaryError("候选 artifact 不完整或摘要不匹配")
    if not 0 <= float(traffic_percent) <= 100:
        raise CanaryError("Canary 流量比例必须在 0 到 100 之间")
    if int(min_observations) < 1:
        raise CanaryError("Canary 最小观测数必须大于 0")
    if not 0 <= float(max_regression_rate) <= 1:
        raise CanaryError("Canary 回归率阈值必须在 0 到 1 之间")
    if float(max_latency_increase_ms) < 0:
        raise CanaryError("Canary latency 阈值不能为负数")
    now = datetime.now(timezone.utc).isoformat()
    deployment: dict[str, Any] = {
        "deployment_id": f"dep-canary-{uuid.uuid4().hex[:12]}",
        "iteration_id": iteration_id,
        "deployment_type": "observation_canary",
        "status": "observing",
        "traffic_percent": float(traffic_percent),
        "min_observations": int(min_observations),
        "max_regression_rate": float(max_regression_rate),
        "max_latency_increase_ms": float(max_latency_increase_ms),
        "observation_count": 0,
        "regression_count": 0,
        "failure_count": 0,
        "regression_rate": 0.0,
        "created_by": actor,
        "artifact_sha256": artifact_sha256,
        "artifacts": {"candidate_snapshot": snapshot},
        "created_at": now,
        "updated_at": now,
    }
    event_type = "iteration.canary.created"
    event_detail = {
        "deployment_id": deployment["deployment_id"],
        "traffic_percent": deployment["traffic_percent"],
        "created_by": actor,
    }
    audit_entry = audit_record(
        "canary.create",
        "deployment",
        deployment["deployment_id"],
        {
            "iteration_id": iteration_id,
            "traffic_percent": deployment["traffic_percent"],
            "min_observations": deployment["min_observations"],
        },
        actor=audit_actor,
    )
    atomic_create = (
        store.views.canary.create_canary_deployment_with_event_and_audit
        if callable(getattr(store.views.canary, "create_canary_deployment_with_event_and_audit", None))
        else None
    )
    try:
        if callable(atomic_create):
            created = atomic_create(deployment, event_type, event_detail, audit_entry)
        else:
            created = store.views.canary.create_canary_deployment(deployment)
    except ConflictError as exc:
        raise CanaryError(str(exc)) from exc
    if not callable(atomic_create):
        store.views.iterations.add_iteration_event(iteration_id, event_type, event_detail)
        audit(
            audit_entry["action"],
            audit_entry["resource_type"],
            audit_entry["resource_id"],
            audit_entry["detail"],
            store=store,
        )
    return created


def public_deployment(deployment: dict[str, Any]) -> dict[str, Any]:
    result = dict(deployment)
    result.pop("artifacts", None)
    return result


def require_canary_promotion_ready(iteration_id: str, store: StoreWithViews) -> None:
    getter = (
        store.views.canary.get_iteration_canary_gate
        if callable(getattr(store.views.canary, "get_iteration_canary_gate", None))
        else None
    )
    if not callable(getter):
        return
    gate = getter(iteration_id)
    if not gate.get("has_canary"):
        return
    if gate.get("passed"):
        return
    statuses = {str(item) for item in gate.get("statuses", [])}
    if "rollback_recommended" in statuses:
        raise CanaryError("Canary 检测到回归，已阻止 full promotion")
    raise CanaryError("Canary 尚未达到晋级所需的最小稳定观测数")


def observe_report(*, report: ReviewReport, agent: RuleEngineOwner, store: StoreWithViews) -> None:
    """Run selected candidate rules without modifying the user-visible report."""
    if report.pipeline_status != PipelineStatus.COMPLETE:
        logger.warning(
            "审查报告完整性为 %s，跳过 Canary 基线观测: %s",
            report.pipeline_status.value,
            report.report_id,
        )
        return
    list_deployments = (
        store.views.canary.list_active_canary_deployments
        if callable(getattr(store.views.canary, "list_active_canary_deployments", None))
        else None
    )
    record_observation = (
        store.views.canary.record_shadow_observation
        if callable(getattr(store.views.canary, "record_shadow_observation", None))
        else None
    )
    if not callable(list_deployments) or not callable(record_observation):
        return
    routing_key = report.source_sha256 or report.current_text_sha256 or report.report_id
    try:
        deployments = list_deployments()
    except Exception:  # noqa: BLE001 - observability cannot affect user traffic
        logger.exception("Canary deployment 列表读取失败，已跳过观测")
        return
    for deployment in deployments:
        deployment_id = str(deployment.get("deployment_id") or "")
        try:
            if not deployment_id or not stable_canary_selected(
                deployment_id,
                routing_key,
                float(deployment.get("traffic_percent", 0)),
            ):
                continue
            observation = _build_observation(report, agent, deployment, routing_key)
            record_observation(deployment_id, dict(observation))
        except Exception as exc:  # noqa: BLE001 - canary must never fail user review
            logger.exception(
                "Canary 观测失败并降级: deployment=%s report=%s",
                deployment_id,
                report.report_id,
            )
            try:
                failed_observation: CanaryObservation = {
                    "report_id": report.report_id,
                    "routing_key_hash": _routing_key_hash(routing_key),
                    "baseline_finding_count": len(_rule_finding_map(report.findings)),
                    "candidate_finding_count": 0,
                    "added_findings": [],
                    "removed_findings": [],
                    "baseline_latency_ms": _baseline_rule_latency(report),
                    "candidate_latency_ms": 0.0,
                    "latency_delta_ms": None,
                    "regression": True,
                    "error_code": "canary_observation_failed",
                    "detail": {"error_type": type(exc).__name__},
                }
                record_observation(deployment_id, dict(failed_observation))
            except Exception:  # noqa: BLE001 - availability boundary
                logger.exception(
                    "Canary 失败观测也无法持久化: deployment=%s",
                    deployment_id,
                )


def _build_observation(
    report: ReviewReport,
    agent: RuleEngineOwner,
    deployment: dict[str, Any],
    routing_key: str,
) -> CanaryObservation:
    snapshot = dict(dict(deployment.get("artifacts") or {}).get("candidate_snapshot") or {})
    if not snapshot:
        raise CanaryError("Canary candidate snapshot 不存在")
    engine = RuleEngine.from_snapshot(agent.rule_engine.rules_path, snapshot)
    contract_type, _label = infer_contract_type(report.contract_name, report.full_text)
    started = time.perf_counter()
    candidate_findings = engine.run(
        report.full_text,
        report.clauses,
        contract_type=contract_type,
        review_perspective=report.review_perspective,
    )
    candidate_latency_ms = (time.perf_counter() - started) * 1000
    baseline_latency_ms = _baseline_rule_latency(report)
    latency_delta_ms = (
        candidate_latency_ms - baseline_latency_ms
        if baseline_latency_ms is not None
        else None
    )
    baseline = _rule_finding_map(report.findings)
    candidate = _rule_finding_map(candidate_findings)
    added = [candidate[key] for key in sorted(candidate.keys() - baseline.keys())]
    removed = [baseline[key] for key in sorted(baseline.keys() - candidate.keys())]
    severe_removed = any(
        item["risk_level"] in {RiskLevel.HIGH.value, RiskLevel.MEDIUM.value}
        for item in removed
    )
    latency_regression = (
        latency_delta_ms is not None
        and latency_delta_ms > float(deployment.get("max_latency_increase_ms", 0))
    )
    return {
        "report_id": report.report_id,
        "routing_key_hash": _routing_key_hash(routing_key),
        "baseline_finding_count": len(baseline),
        "candidate_finding_count": len(candidate),
        "added_findings": added,
        "removed_findings": removed,
        "baseline_latency_ms": baseline_latency_ms,
        "candidate_latency_ms": candidate_latency_ms,
        "latency_delta_ms": latency_delta_ms,
        "regression": severe_removed or latency_regression,
        "error_code": None,
        "detail": {
            "severe_removed": severe_removed,
            "latency_regression": latency_regression,
        },
    }


def _rule_finding_map(findings: list[Finding]) -> dict[str, CanaryFinding]:
    result: dict[str, CanaryFinding] = {}
    for finding in findings:
        if finding.evidence.source_type != SourceType.RULE:
            continue
        item: CanaryFinding = {
            "rule_id": finding.evidence.rule_id or "",
            "clause_id": finding.clause_id,
            "finding_type": finding.finding_type.value,
            "risk_level": finding.risk_level.value,
        }
        key = json.dumps(item, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        result[key] = item
    return result


def _baseline_rule_latency(report: ReviewReport) -> float | None:
    step = next((item for item in report.trace if item.step == "rule_engine"), None)
    return float(step.duration_ms) if step and step.duration_ms is not None else None


def _routing_key_hash(routing_key: str) -> str:
    return hashlib.sha256(routing_key.encode("utf-8")).hexdigest()


def _snapshot_digest(snapshot: dict[str, Any]) -> str:
    payload = json.dumps(snapshot, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _require_store(store: StoreWithViews, method: str) -> None:
    view = view_for(store, method)
    if (
        not hasattr(store.views.iterations, "get_iteration_run")
        or view is None
        or not hasattr(view, method)
    ):
        raise CanaryError("Canary 需要 PostgreSQL 控制平面")
