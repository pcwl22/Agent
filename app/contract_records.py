"""Stored contract and agent execution metadata (never contract text)."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Literal

from pydantic import BaseModel, Field


class ContractRecord(BaseModel):
    contract_id: str
    tenant_id: str
    user_id: str
    filename: str = Field(max_length=255)
    contract_type: str = "unknown"
    status: Literal["uploaded", "reviewing", "completed", "failed"] = "uploaded"
    file_path: str
    sha256: str
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class ContractListItem(BaseModel):
    contract_id: str
    filename: str
    contract_type: str
    status: str
    created_at: datetime
    latest_task_id: str | None = None
    task_status: str | None = None
    report_id: str | None = None


def contract_list_item(contract: ContractRecord, job=None) -> dict:
    result = ContractListItem.model_validate(contract.model_dump()).model_dump(mode="json")
    if job is not None:
        result.update(latest_task_id=job.job_id, task_status=job.status.value, report_id=job.report_id)
        result["status"] = ("completed" if job.status.value == "succeeded" else
                            "reviewing" if job.status.value in {"queued", "running"} else "failed")
    return result


class AgentExecutionRecord(BaseModel):
    execution_id: str
    tenant_id: str
    contract_id: str
    task_id: str
    agent_name: str
    input_summary: str = ""
    output_summary: str = ""
    status: Literal["waiting", "running", "completed", "failed"]
    duration_ms: float | None = None
    error: str = ""
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
