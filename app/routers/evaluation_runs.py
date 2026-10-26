"""Evaluation preview, trend recording, holdout, and reset routes."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException

from app import evaluation
from app.services.store_access import audit, audit_record
from app.auth import ActorContext, require_api_key, require_roles, require_scopes
from app.dependencies import get_tenant_agent, get_tenant_store
from app.ports.errors import AuditWriteError
from app.routers.evaluation_support import (
    eligible_verified_real_samples,
    load_evaluation_trend,
    load_real_samples,
)
from app.schemas import EvaluationAggregateSummary, EvaluationSummary

router = APIRouter()


@router.get(
    "/evaluation/summary",
    response_model=EvaluationSummary,
    dependencies=[Depends(require_scopes("evaluation:read"))],
)
def evaluation_summary(
    agent: Any = Depends(get_tenant_agent),
    store: Any = Depends(get_tenant_store),
) -> EvaluationSummary:
    """返回样本评估预览,不写入趋势记录。"""
    samples = load_real_samples(store)
    return evaluation.build_evaluation_summary(
        agent=agent,
        samples=eligible_verified_real_samples(
            samples,
            allowed_splits=frozenset({"validation"}),
        ),
        trend=load_evaluation_trend(store),
    )


@router.post(
    "/evaluation/runs",
    response_model=EvaluationSummary,
    dependencies=[Depends(require_scopes("evaluation:write"))],
)
def create_evaluation_run(
    actor_context: ActorContext = Depends(require_api_key),
    agent: Any = Depends(get_tenant_agent),
    store: Any = Depends(get_tenant_store),
) -> EvaluationSummary:
    """执行评估并记录一次不可变趋势快照。"""
    samples = load_real_samples(store)
    eligible_samples = eligible_verified_real_samples(
        samples,
        allowed_splits=frozenset({"validation"}),
    )
    summary = evaluation.build_evaluation_summary(
        agent=agent,
        samples=eligible_samples,
        trend=load_evaluation_trend(store),
    )
    run = {
        "created_at": datetime.now(timezone.utc).isoformat(),
        "cases": summary.cases,
        "passed": summary.passed,
        "failed": summary.failed,
        "average_recall": summary.average_recall,
        "missed": summary.missed,
        "violations": summary.violations,
        "unexpected": summary.unexpected,
    }
    audit_entry = audit_record(
        "evaluation.run.create",
        "evaluation_run",
        run["created_at"],
        {
            "cases": summary.cases,
            "failed": summary.failed,
            "unexpected": summary.unexpected,
            "real_samples_observed": len(samples),
            "real_samples_eligible": len(eligible_samples),
        },
        actor=actor_context,
    )
    atomic_record = getattr(store.views.evaluation, "record_evaluation_run_with_audit", None)
    if callable(atomic_record):
        try:
            atomic_record(run, audit_entry)
        except AuditWriteError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
    elif hasattr(store.views.evaluation, "record_evaluation_run"):
        store.views.evaluation.record_evaluation_run(run)
    else:
        evaluation.record_evaluation_run(summary)
    if not callable(atomic_record):
        audit(
            "evaluation.run.create",
            "evaluation_run",
            run["created_at"],
            audit_entry["detail"],
            store=store,
            actor=actor_context,
        )
    return summary


@router.get(
    "/evaluation/holdout-summary",
    response_model=EvaluationAggregateSummary,
    dependencies=[Depends(require_scopes("evaluation:verify"))],
)
def holdout_summary(
    _actor_context: ActorContext = Depends(
        require_roles("evaluation_curator", "system_admin")
    ),
    agent: Any = Depends(get_tenant_agent),
    store: Any = Depends(get_tenant_store),
) -> EvaluationAggregateSummary:
    """Return holdout aggregate metrics without exposing case identities or labels."""
    samples = eligible_verified_real_samples(
        load_real_samples(store),
        allowed_splits=frozenset({"holdout"}),
    )
    summary = evaluation.build_summary_from_cases(samples, trend=[], agent=agent)
    return EvaluationAggregateSummary(
        cases=summary.cases,
        passed=summary.passed,
        failed=summary.failed,
        average_recall=summary.average_recall,
        missed=summary.missed,
        violations=summary.violations,
        unexpected=summary.unexpected,
    )


@router.delete(
    "/evaluation/runs",
    dependencies=[Depends(require_scopes("evaluation:write"))],
)
def reset_evaluation_runs(
    actor_context: ActorContext = Depends(require_api_key),
    store: Any = Depends(get_tenant_store),
) -> dict[str, str]:
    """清空评估趋势记录，不影响真实样本、规则和反馈数据。"""
    audit_entry = audit_record(
        "evaluation.run.reset",
        "evaluation_run",
        "all",
        {},
        actor=actor_context,
    )
    atomic_reset = getattr(store.views.evaluation, "reset_evaluation_runs_with_audit", None)
    if callable(atomic_reset):
        try:
            atomic_reset(audit_entry)
        except AuditWriteError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
    elif hasattr(store.views.evaluation, "reset_evaluation_runs"):
        store.views.evaluation.reset_evaluation_runs()
    else:
        evaluation.reset_evaluation_runs()
    if not callable(atomic_reset):
        audit(
            "evaluation.run.reset",
            "evaluation_run",
            "all",
            {},
            store=store,
            actor=actor_context,
        )
    return {"status": "reset"}
