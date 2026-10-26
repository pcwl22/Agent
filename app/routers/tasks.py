"""Tenant-scoped multi-agent task progress."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException

from app.auth import ActorContext, require_api_key, require_scopes
from app.cache.redis_client import get_agent_run_status, get_agent_step_status
from app.dependencies import get_tenant_store


router = APIRouter(
    dependencies=[Depends(require_api_key), Depends(require_scopes("contract:review"))]
)
_AGENTS = ("document_agent", "clause_agent", "risk_agent", "report_agent")


@router.get("/tasks/{task_id}")
def get_task(
    task_id: str,
    actor: ActorContext = Depends(require_api_key),
    store: Any = Depends(get_tenant_store),
) -> dict[str, Any]:
    job = store.views.jobs.get_job(task_id)
    if job is None:
        raise HTTPException(status_code=404, detail="任务不存在")
    latest = {record.agent_name: record for record in store.views.contracts.list_agent_executions(task_id)}
    agents: list[dict[str, Any]] = [
        {
            "name": name,
            "status": latest[name].status if name in latest else "waiting",
            "duration_ms": latest[name].duration_ms if name in latest else None,
        }
        for name in _AGENTS
    ]
    try:
        for item in agents:
            live_step = get_agent_step_status(actor.tenant_id, task_id, item["name"])
            if (live_step and live_step.get("status") in {"waiting", "running", "completed", "failed"}
                    and (job.status.value == "running" or item["name"] not in latest)):
                item["status"] = live_step["status"]
                item["duration_ms"] = live_step.get("duration_ms")
    except Exception:  # noqa: BLE001
        pass
    current_agent = next((item["name"] for item in agents if item["status"] == "running"), None)
    try:
        live = get_agent_run_status(actor.tenant_id, task_id)
    except Exception:  # noqa: BLE001
        live = None
    if (live and live.get("agent_name") in _AGENTS
            and live.get("status") in {"waiting", "running", "completed", "failed"}
            and (job.status.value == "running" or live["agent_name"] not in latest)):
        for item in agents:
            if item["name"] == live["agent_name"]:
                item["status"] = live.get("status", item["status"])
                item["duration_ms"] = live.get("duration_ms", item["duration_ms"])
        if live.get("status") == "running":
            current_agent = live["agent_name"]
    if job.status.value == "running" and current_agent is None:
        current_agent = next((item["name"] for item in agents if item["status"] == "waiting"), None)
    if job.status.value != "running":
        current_agent = None
    return {
        "task_id": task_id,
        "status": job.status.value,
        "current_agent": current_agent,
        "agents": agents,
        "report_id": job.report_id,
    }
