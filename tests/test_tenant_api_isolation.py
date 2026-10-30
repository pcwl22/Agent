"""API-level PostgreSQL isolation for authenticated enterprise tenants."""
from __future__ import annotations

import hashlib
import json
import os
import uuid
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

from app import api, dependencies
from app.config import settings
from app.models import ReviewReport
from app.models import JobStatus, ReviewJob
from app.contract_records import ContractRecord


def _credential(credential_id: str, actor_id: str, tenant_id: str, key: str) -> dict:
    return {
        "credential_id": credential_id,
        "actor_id": actor_id,
        "tenant_id": tenant_id,
        "roles": ["system_admin"],
        "scopes": ["*"],
        "key_sha256": hashlib.sha256(key.encode("utf-8")).hexdigest(),
        "expires_at": None,
        "revoked": False,
    }


@pytest.fixture
def tenant_api(monkeypatch, inmemory_store):
    database_url = os.getenv("TEST_DATABASE_URL")
    if not database_url:
        pytest.skip("Set TEST_DATABASE_URL to run tenant API integration tests")

    import psycopg

    from app.postgres_store import PostgresStore

    suffix = uuid.uuid4().hex[:10]
    tenant_a_id = f"tenant-api-a-{suffix}"
    tenant_b_id = f"tenant-api-b-{suffix}"
    for tenant_id in (tenant_a_id, tenant_b_id):
        with psycopg.connect(database_url) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT set_config('app.tenant_id', %s, true)",
                    (tenant_id,),
                )
                cur.execute(
                    "INSERT INTO tenants (tenant_id, display_name) VALUES (%s, %s) "
                    "ON CONFLICT (tenant_id) DO NOTHING",
                    (tenant_id, tenant_id),
                )
    root = PostgresStore(database_url)
    tenant_a = root.for_tenant(tenant_a_id)
    tenant_b = root.for_tenant(tenant_b_id)
    monkeypatch.setattr(settings, "app_api_key", "")
    monkeypatch.setattr(
        settings,
        "app_api_credentials_json",
        json.dumps(
            [
                _credential("credential-a", "admin-a", tenant_a_id, "secret-a"),
                _credential("credential-b", "admin-b", tenant_b_id, "secret-b"),
            ]
        ),
    )
    dependencies.set_store_override(root)
    try:
        yield TestClient(api.app), tenant_a, tenant_b
    finally:
        dependencies.reset_overrides()
        tenant_a.close()
        tenant_b.close()
        root.close()


def _headers(key: str) -> dict[str, str]:
    return {"X-API-Key": key}


def test_contract_report_exports_and_task_metadata_are_tenant_bound(tenant_api):
    client, tenant_a, tenant_b = tenant_api
    suffix = uuid.uuid4().hex
    contract_id, task_id, report_id = f"contract-{suffix}", f"task-{suffix}", f"report-{suffix}"
    tenant_a.views.contracts.create_contract(ContractRecord(
        contract_id=contract_id, tenant_id=tenant_a.tenant_id, user_id="admin-a",
        filename="a.txt", file_path="/private/a.txt", sha256="a" * 64,
    ))
    tenant_a.views.reports.save_report(ReviewReport(report_id=report_id, contract_name="Tenant A", full_text="Private A"))
    tenant_a.views.jobs.save_job(ReviewJob(job_id=task_id, filename="a.txt", status=JobStatus.SUCCEEDED, report_id=report_id))
    tenant_a.views.contracts.link_contract_task(contract_id, task_id)
    for format in ("json", "markdown", "docx", "pdf"):
        path = f"/contracts/{contract_id}/report?format={format}"
        assert client.get(path, headers=_headers("secret-a")).status_code == 200
        assert client.get(path, headers=_headers("secret-b")).status_code == 404
        if format != "json":
            assert client.get(f"/report/{report_id}/export?format={format}", headers=_headers("secret-b")).status_code == 404
    assert client.get(f"/tasks/{task_id}", headers=_headers("secret-b")).status_code == 404
    assert client.get("/contracts", headers=_headers("secret-b")).json()["items"] == []
    item = client.get("/contracts", headers=_headers("secret-a")).json()["items"][0]
    assert item["report_id"] == report_id and item["latest_task_id"] == task_id
    assert tenant_b.views.audit.list_audit_logs() == []


def test_reports_candidates_and_iterations_are_isolated_by_authenticated_tenant(
    tenant_api,
) -> None:
    client, tenant_a, tenant_b = tenant_api
    token = uuid.uuid4().hex[:12]
    report_a_id = f"rpt-tenant-a-{token}"
    report_b_id = f"rpt-tenant-b-{token}"
    candidate_a_id = f"cand-tenant-a-{token}"
    candidate_b_id = f"cand-tenant-b-{token}"
    iteration_a_id = f"iter-tenant-a-{token}"
    iteration_b_id = f"iter-tenant-b-{token}"
    now = datetime.now(timezone.utc).isoformat()

    tenant_a.views.reports.save_report(
        ReviewReport(
            report_id=report_a_id,
            contract_name="Tenant A contract",
            full_text="Tenant A text",
        )
    )
    tenant_b.views.reports.save_report(
        ReviewReport(
            report_id=report_b_id,
            contract_name="Tenant B contract",
            full_text="Tenant B text",
        )
    )
    for store, candidate_id, iteration_id, label in (
        (tenant_a, candidate_a_id, iteration_a_id, "A"),
        (tenant_b, candidate_b_id, iteration_b_id, "B"),
    ):
        store.views.rules.create_rule_candidate(
            {
                "candidate_id": candidate_id,
                "rule_id": f"R-TENANT-{label}",
                "title": f"Tenant {label} candidate",
                "action": "promote",
                "priority": "medium",
                "recommendation": f"Tenant {label} only",
                "examples": [],
                "status": "open",
                "created_by": f"admin-{label.lower()}",
                "created_at": now,
            }
        )
        store.views.iterations.create_iteration_run(
            {
                "iteration_id": iteration_id,
                "candidate_id": candidate_id,
                "mode": "shadow",
                "status": "evaluated",
                "baseline_revision": 0,
                "proposer_actor": f"admin-{label.lower()}",
                "policy": {},
                "result": {},
                "artifacts": {},
                "created_at": now,
                "updated_at": now,
            }
        )

    try:
        reports_a = client.get("/reports", headers=_headers("secret-a"))
        reports_b = client.get("/reports", headers=_headers("secret-b"))
        candidates_a = client.get(
            "/feedback/rule-candidates",
            params={"status": "all"},
            headers=_headers("secret-a"),
        )
        candidates_b = client.get(
            "/feedback/rule-candidates",
            params={"status": "all"},
            headers=_headers("secret-b"),
        )
        iterations_a = client.get("/iterations", headers=_headers("secret-a"))
        iterations_b = client.get("/iterations", headers=_headers("secret-b"))

        for response in (
            reports_a,
            reports_b,
            candidates_a,
            candidates_b,
            iterations_a,
            iterations_b,
        ):
            assert response.status_code == 200, response.text

        report_ids_a = {item["report_id"] for item in reports_a.json()["items"]}
        report_ids_b = {item["report_id"] for item in reports_b.json()["items"]}
        candidate_ids_a = {
            item["candidate_id"] for item in candidates_a.json()["items"]
        }
        candidate_ids_b = {
            item["candidate_id"] for item in candidates_b.json()["items"]
        }
        iteration_ids_a = {item["iteration_id"] for item in iterations_a.json()}
        iteration_ids_b = {item["iteration_id"] for item in iterations_b.json()}

        assert report_a_id in report_ids_a and report_b_id not in report_ids_a
        assert report_b_id in report_ids_b and report_a_id not in report_ids_b
        assert candidate_a_id in candidate_ids_a and candidate_b_id not in candidate_ids_a
        assert candidate_b_id in candidate_ids_b and candidate_a_id not in candidate_ids_b
        assert iteration_a_id in iteration_ids_a and iteration_b_id not in iteration_ids_a
        assert iteration_b_id in iteration_ids_b and iteration_a_id not in iteration_ids_b
    finally:
        tenant_a.views.reports.delete_report(report_a_id)
        tenant_b.views.reports.delete_report(report_b_id)
        tenant_a.views.rules.delete_rule_candidate(candidate_a_id)
        tenant_b.views.rules.delete_rule_candidate(candidate_b_id)
