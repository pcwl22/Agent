"""PostgreSQL RLS integration coverage for tenant-bound store views."""
from __future__ import annotations

import os
import uuid
from datetime import datetime, timezone

import pytest

from app.models import JobStatus, ReviewJob, ReviewReport
from app.contract_records import AgentExecutionRecord, ContractRecord


@pytest.fixture
def tenant_stores():
    database_url = os.getenv("TEST_DATABASE_URL")
    if not database_url:
        pytest.skip("Set TEST_DATABASE_URL to run PostgreSQL tenant isolation tests")
    import psycopg

    from app.postgres_store import PostgresStore

    tenant_suffix = uuid.uuid4().hex[:10]
    tenant_ids = (
        f"tenant-isolation-a-{tenant_suffix}",
        f"tenant-isolation-b-{tenant_suffix}",
    )
    for tenant_id in tenant_ids:
        with psycopg.connect(database_url) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT set_config('app.tenant_id', %s, true)",
                    (tenant_id,),
                )
                cur.execute(
                    """
                    INSERT INTO tenants (tenant_id, display_name)
                    VALUES (%s, %s)
                    ON CONFLICT (tenant_id) DO NOTHING
                    """,
                    (tenant_id, tenant_id),
                )

    owner = PostgresStore(database_url, pool_min_size=1, pool_max_size=1)
    tenant_a = owner.for_tenant(tenant_ids[0])
    tenant_b = owner.for_tenant(tenant_ids[1])
    try:
        yield tenant_a, tenant_b
    finally:
        tenant_a.close()
        tenant_b.close()
        owner.close()


def _report(report_id: str, tenant_label: str) -> ReviewReport:
    return ReviewReport(
        report_id=report_id,
        contract_name=f"{tenant_label} contract",
        full_text=f"confidential text for {tenant_label}",
    )


def test_contracts_and_agent_executions_are_tenant_isolated(tenant_stores):
    tenant_a, tenant_b = tenant_stores
    a_id = str(uuid.uuid4())
    b_id = str(uuid.uuid4())
    tenant_a.views.contracts.create_contract(ContractRecord(
        contract_id=a_id, tenant_id=tenant_a.tenant_id, user_id="actor-a",
        filename="a.txt", file_path="/private/a.txt", sha256="a" * 64,
    ))
    tenant_b.views.contracts.create_contract(ContractRecord(
        contract_id=b_id, tenant_id=tenant_b.tenant_id, user_id="actor-b",
        filename="b.txt", file_path="/private/b.txt", sha256="b" * 64,
    ))
    assert tenant_a.views.contracts.get_contract(a_id) is not None
    assert tenant_a.views.contracts.get_contract(b_id) is None
    assert tenant_b.views.contracts.get_contract(a_id) is None
    assert [item["contract_id"] for item in tenant_a.views.contracts.list_contracts()["items"]] == [a_id]
    assert [item["contract_id"] for item in tenant_b.views.contracts.list_contracts()["items"]] == [b_id]

    task_id = str(uuid.uuid4())
    tenant_a.views.contracts.save_agent_execution(AgentExecutionRecord(
        execution_id=str(uuid.uuid4()), tenant_id=tenant_a.tenant_id,
        contract_id=a_id, task_id=task_id, agent_name="document_agent", status="completed",
    ))
    tenant_b.views.contracts.save_agent_execution(AgentExecutionRecord(
        execution_id=str(uuid.uuid4()), tenant_id=tenant_b.tenant_id,
        contract_id=b_id, task_id=task_id, agent_name="document_agent", status="failed",
    ))
    assert [item.status for item in tenant_a.views.contracts.list_agent_executions(task_id)] == ["completed"]
    assert [item.status for item in tenant_b.views.contracts.list_agent_executions(task_id)] == ["failed"]

    a_task = f"job-contract-a-{uuid.uuid4().hex}"
    b_task = f"job-contract-b-{uuid.uuid4().hex}"
    tenant_a.views.jobs.save_job(ReviewJob(job_id=a_task, status=JobStatus.QUEUED, filename="a.txt"))
    tenant_b.views.jobs.save_job(ReviewJob(job_id=b_task, status=JobStatus.QUEUED, filename="b.txt"))
    tenant_a.views.contracts.link_contract_task(a_id, a_task)
    tenant_b.views.contracts.link_contract_task(b_id, b_task)
    assert tenant_a.views.contracts.get_contract_for_task(a_task) == a_id
    assert tenant_a.views.contracts.get_contract_for_task(b_task) is None
    assert tenant_b.views.contracts.get_contract_for_task(a_task) is None
    assert tenant_b.views.contracts.get_contract_for_task(b_task) == b_id
    assert tenant_a.views.contracts.get_latest_contract_task(a_id).job_id == a_task
    assert tenant_b.views.contracts.get_latest_contract_task(a_id) is None
    assert tenant_a.views.contracts.get_latest_contract_task(b_id) is None
    item = tenant_a.views.contracts.list_contracts()["items"][0]
    assert item["latest_task_id"] == a_task
    assert item["status"] == "reviewing"
    assert item["report_id"] is None

    report = _report(f"report-contract-{uuid.uuid4().hex}", "tenant-a")
    tenant_a.views.reports.save_report(report)
    newer = ReviewJob(job_id=f"job-latest-{uuid.uuid4().hex}", status=JobStatus.SUCCEEDED,
                      filename="a.txt", report_id=report.report_id)
    tenant_a.views.jobs.save_job(newer)
    tenant_a.views.contracts.link_contract_task(a_id, newer.job_id)
    assert tenant_a.views.contracts.get_latest_contract_task(a_id).job_id == newer.job_id
    item = tenant_a.views.contracts.list_contracts()["items"][0]
    assert item["status"] == "completed"
    assert item["report_id"] == report.report_id
    assert tenant_b.views.reports.get_report(report.report_id) is None


def _candidate(candidate_id: str, tenant_label: str) -> dict[str, object]:
    return {
        "candidate_id": candidate_id,
        "rule_id": f"R-{tenant_label}",
        "title": f"{tenant_label} candidate",
        "action": "promote",
        "priority": "medium",
        "recommendation": f"recommendation for {tenant_label}",
        "examples": [],
        "status": "open",
        "created_at": datetime.now(timezone.utc).isoformat(),
    }


def _iteration(iteration_id: str, candidate_id: str) -> dict[str, object]:
    now = datetime.now(timezone.utc).isoformat()
    return {
        "iteration_id": iteration_id,
        "candidate_id": candidate_id,
        "mode": "shadow",
        "status": "pending",
        "baseline_revision": 0,
        "policy": {},
        "result": {},
        "created_at": now,
        "updated_at": now,
    }


def test_runtime_rule_default_scope_is_initialized_per_tenant(tenant_stores):
    tenant_a, tenant_b = tenant_stores
    snapshot_a = {
        "version": "tenant-a-initial",
        "contract_type": "general_commercial",
        "aliases": {},
        "rules": [{"id": "R-TENANT-A", "type": "presence", "title": "A"}],
    }
    snapshot_b = {
        "version": "tenant-b-initial",
        "contract_type": "general_commercial",
        "aliases": {},
        "rules": [{"id": "R-TENANT-B", "type": "presence", "title": "B"}],
    }

    try:
        saved_a = tenant_a.views.rules.save_rule_runtime_state(snapshot_a, expected_revision=0)
        saved_b = tenant_b.views.rules.save_rule_runtime_state(snapshot_b, expected_revision=0)

        assert saved_a is not None and saved_a["revision"] == 1
        assert saved_b is not None and saved_b["revision"] == 1
        assert tenant_a.views.rules.get_rule_runtime_state()["version"] == "tenant-a-initial"
        assert tenant_b.views.rules.get_rule_runtime_state()["version"] == "tenant-b-initial"
    finally:
        for store in tenant_stores:
            with store._connect() as conn:
                with conn.cursor() as cur:
                    cur.execute("DELETE FROM rule_runtime_state WHERE scope = 'default'")


def test_tenants_cannot_observe_each_others_reports_candidates_iterations_or_audits(
    tenant_stores,
):
    tenant_a, tenant_b = tenant_stores
    suffix = uuid.uuid4().hex[:12]
    report_a = f"rpt-tenant-a-{suffix}"
    report_b = f"rpt-tenant-b-{suffix}"
    candidate_a = f"cand-tenant-a-{suffix}"
    candidate_b = f"cand-tenant-b-{suffix}"
    iteration_a = f"iter-tenant-a-{suffix}"
    iteration_b = f"iter-tenant-b-{suffix}"
    audit_a = f"audit-tenant-a-{suffix}"
    audit_b = f"audit-tenant-b-{suffix}"

    tenant_a.views.reports.save_report(_report(report_a, "tenant-a"))
    tenant_b.views.reports.save_report(_report(report_b, "tenant-b"))
    tenant_a.views.rules.create_rule_candidate(_candidate(candidate_a, "tenant-a"))
    tenant_b.views.rules.create_rule_candidate(_candidate(candidate_b, "tenant-b"))
    tenant_a.views.iterations.create_iteration_run(_iteration(iteration_a, candidate_a))
    tenant_b.views.iterations.create_iteration_run(_iteration(iteration_b, candidate_b))
    tenant_a.views.audit.add_audit("tenant.test", "isolation", audit_a, {"tenant": "a"})
    tenant_b.views.audit.add_audit("tenant.test", "isolation", audit_b, {"tenant": "b"})

    assert tenant_a.views.reports.get_report(report_a) is not None
    assert tenant_a.views.reports.get_report(report_b) is None
    assert tenant_b.views.reports.get_report(report_b) is not None
    assert tenant_b.views.reports.get_report(report_a) is None

    candidates_seen_by_a = {
        item["candidate_id"] for item in tenant_a.views.rules.list_rule_candidates("all")
    }
    candidates_seen_by_b = {
        item["candidate_id"] for item in tenant_b.views.rules.list_rule_candidates("all")
    }
    assert candidate_a in candidates_seen_by_a
    assert candidate_b not in candidates_seen_by_a
    assert candidate_b in candidates_seen_by_b
    assert candidate_a not in candidates_seen_by_b

    iterations_seen_by_a = {
        item["iteration_id"] for item in tenant_a.views.iterations.list_iteration_runs(limit=500)
    }
    iterations_seen_by_b = {
        item["iteration_id"] for item in tenant_b.views.iterations.list_iteration_runs(limit=500)
    }
    assert iteration_a in iterations_seen_by_a
    assert iteration_b not in iterations_seen_by_a
    assert iteration_b in iterations_seen_by_b
    assert iteration_a not in iterations_seen_by_b

    audits_seen_by_a = {
        entry.resource_id for entry in tenant_a.views.audit.list_audit_logs(limit=500)
    }
    audits_seen_by_b = {
        entry.resource_id for entry in tenant_b.views.audit.list_audit_logs(limit=500)
    }
    assert audit_a in audits_seen_by_a
    assert audit_b not in audits_seen_by_a
    assert audit_b in audits_seen_by_b
    assert audit_a not in audits_seen_by_b


def test_rule_candidate_ids_are_tenant_local(tenant_stores):
    tenant_a, tenant_b = tenant_stores
    candidate_id = f"cand-shared-{uuid.uuid4().hex[:12]}"

    try:
        created_a = tenant_a.views.rules.create_rule_candidate(_candidate(candidate_id, "tenant-a"))
        created_b = tenant_b.views.rules.create_rule_candidate(_candidate(candidate_id, "tenant-b"))

        assert created_a["candidate_id"] == candidate_id
        assert created_a["rule_id"] == "R-tenant-a"
        assert created_b["candidate_id"] == candidate_id
        assert created_b["rule_id"] == "R-tenant-b"
        assert {
            item["rule_id"]
            for item in tenant_a.views.rules.list_rule_candidates("all")
            if item["candidate_id"] == candidate_id
        } == {"R-tenant-a"}
        assert {
            item["rule_id"]
            for item in tenant_b.views.rules.list_rule_candidates("all")
            if item["candidate_id"] == candidate_id
        } == {"R-tenant-b"}
    finally:
        tenant_a.views.rules.delete_rule_candidate(candidate_id)
        tenant_b.views.rules.delete_rule_candidate(candidate_id)


def test_reused_connection_rebinds_transaction_local_tenant_context(tenant_stores):
    tenant_a, tenant_b = tenant_stores

    def connection_context(store):
        with store._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT pg_backend_pid(), current_setting('app.tenant_id', true)"
                )
                return cur.fetchone()

    a_first = connection_context(tenant_a)
    b = connection_context(tenant_b)
    a_second = connection_context(tenant_a)
    with tenant_a._pool.connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT pg_backend_pid(), "
                "current_setting('app.tenant_id', true), current_user"
            )
            unbound = cur.fetchone()

    assert a_first[0] == b[0] == a_second[0] == unbound[0]
    assert a_first[1] == tenant_a.tenant_id
    assert b[1] == tenant_b.tenant_id
    assert a_second[1] == tenant_a.tenant_id
    assert unbound[1] in (None, "")
    assert unbound[2] != "contract_agent_runtime"


def test_worker_batch_claims_jobs_only_from_bound_tenant(tenant_stores, monkeypatch):
    from app.routers import jobs as jobs_router
    from app.services import job_execution

    tenant_a, tenant_b = tenant_stores
    suffix = uuid.uuid4().hex[:12]
    job_a = ReviewJob(
        job_id=f"job-tenant-a-{suffix}",
        status=JobStatus.QUEUED,
        filename="tenant-a.txt",
    )
    job_b = ReviewJob(
        job_id=f"job-tenant-b-{suffix}",
        status=JobStatus.QUEUED,
        filename="tenant-b.txt",
    )
    tenant_a.views.jobs.save_job(job_a)
    tenant_b.views.jobs.save_job(job_b)
    claimed: list[str] = []

    monkeypatch.setattr(
        job_execution,
        "run_review_job",
        lambda *args, **kwargs: claimed.append(
            (kwargs.get("claimed_job") or args[-1]).job_id
        ),
    )

    processed = jobs_router.run_queued_jobs_once(
        limit=2,
        store=tenant_a,
        agent=object(),
        worker_id="worker-tenant-a",
    )

    assert processed == 1
    assert claimed == [job_a.job_id]
    assert tenant_a.views.jobs.get_job(job_a.job_id).status == JobStatus.RUNNING
    assert tenant_b.views.jobs.get_job(job_b.job_id).status == JobStatus.QUEUED
