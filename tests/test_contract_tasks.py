"""Contract review tasks expose tenant-scoped agent progress."""
from __future__ import annotations

from fastapi.testclient import TestClient
import uuid

from app.agent import ContractReviewAgent
from app.api import app
from app.cache.redis_client import set_agent_run_status
from app.config import settings
from app.dependencies import get_store
from app.models import JobStatus, ReviewJob
from app.services.job_execution import run_review_job


def test_uploaded_contract_runs_through_agents_and_task_status(tmp_path, monkeypatch, inmemory_store):
    monkeypatch.setattr(settings, "contract_store_dir", str(tmp_path / "contracts"))
    monkeypatch.setattr(settings, "report_store_dir", str(tmp_path / "reports"))
    monkeypatch.setattr(settings, "job_run_inline", False)
    monkeypatch.setattr(settings, "database_url", "")
    agent = ContractReviewAgent()
    agent.llm_reviewer.review_clauses = lambda *_args, **_kwargs: ([], {"degraded": False})
    store = get_store()

    with TestClient(app) as client:
        uploaded = client.post(
            "/contracts/upload",
            files={"file": ("contract.txt", "第一条 付款。双方应在十日内付款。".encode(), "text/plain")},
        )
        assert uploaded.status_code == 201
        contract_id = uploaded.json()["contract_id"]
        created = client.post(f"/contracts/{contract_id}/review")
        assert created.status_code == 202
        task_id = created.json()["task_id"]
        assert store.views.contracts.get_contract_for_task(task_id) == contract_id

        queued = client.get(f"/tasks/{task_id}")
        assert queued.status_code == 200
        assert queued.json()["status"] == "queued"
        assert all(item["status"] == "waiting" for item in queued.json()["agents"])

        run_review_job(task_id, None, "contract.txt", store=store, agent=agent)
        completed = client.get(f"/tasks/{task_id}")
        assert completed.status_code == 200
        assert completed.json()["status"] == "succeeded"
        assert completed.json()["report_id"]
        assert [item["status"] for item in completed.json()["agents"]] == ["completed"] * 4
        assert len(store.views.contracts.list_agent_executions(task_id)) == 4

        # An expired cache write must not regress durable terminal progress.
        set_agent_run_status("default", task_id, agent_name="report_agent", status="running")
        terminal = client.get(f"/tasks/{task_id}").json()
        assert terminal["current_agent"] is None
        assert [item["status"] for item in terminal["agents"]] == ["completed"] * 4

        assert client.get("/tasks/nonexistent").status_code == 404


def test_legacy_review_job_exposes_agent_progress_from_runtime_cache(inmemory_store):
    store = get_store()
    task_id = f"job-{uuid.uuid4().hex}"
    store.views.jobs.save_job(ReviewJob(job_id=task_id, status=JobStatus.RUNNING, filename="legacy.txt"))
    set_agent_run_status("default", task_id, agent_name="document_agent", status="completed", duration_ms=8.0)
    set_agent_run_status("default", task_id, agent_name="clause_agent", status="running")
    with TestClient(app) as client:
        response = client.get(f"/tasks/{task_id}")
    assert response.status_code == 200
    assert response.json()["current_agent"] == "clause_agent"
    assert [item["status"] for item in response.json()["agents"]][:2] == [
        "completed", "running",
    ]
