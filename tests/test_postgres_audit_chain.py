"""TDD coverage for tenant-scoped append-only PostgreSQL audit chains."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import os
import uuid

import pytest

from app.models import JobStatus, ReviewJob


@pytest.fixture
def audit_tenant_stores():
    database_url = os.getenv("TEST_DATABASE_URL")
    if not database_url:
        pytest.skip("Set TEST_DATABASE_URL to run PostgreSQL audit-chain tests")
    import psycopg

    from app.postgres_store import PostgresStore

    tenant_ids = ("tenant-audit-chain-a", "tenant-audit-chain-b")
    for tenant_id in tenant_ids:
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

    owner = PostgresStore(database_url, pool_min_size=1, pool_max_size=8)
    stores = tuple(owner.for_tenant(tenant_id) for tenant_id in tenant_ids)
    try:
        yield database_url, stores[0], stores[1]
    finally:
        for store in stores:
            store.close()
        owner.close()


def test_each_tenant_has_an_independent_continuous_hash_chain(audit_tenant_stores):
    _database_url, tenant_a, tenant_b = audit_tenant_stores
    suffix = uuid.uuid4().hex

    first_a = tenant_a.views.audit.append_audit(
        "audit.test",
        "chain",
        f"a-1-{suffix}",
        {"value": 1},
        actor_id="actor-a",
        credential_id="credential-a",
        request_id=f"request-a-{suffix}",
        request_method="POST",
        request_path="/audit-test",
    )
    second_a = tenant_a.views.audit.add_audit(
        "audit.test", "chain", f"a-2-{suffix}", {"value": 2}
    )
    first_b = tenant_b.views.audit.add_audit(
        "audit.test", "chain", f"b-1-{suffix}", {"value": 1}
    )

    assert first_a.tenant_id == second_a.tenant_id == "tenant-audit-chain-a"
    assert first_b.tenant_id == "tenant-audit-chain-b"
    assert second_a.tenant_sequence == first_a.tenant_sequence + 1
    assert second_a.prev_hash == first_a.event_hash
    assert first_b.tenant_sequence >= 1
    assert len(first_a.event_hash) == len(second_a.event_hash) == 64
    assert first_a.actor_id == "actor-a"
    assert first_a.credential_id == "credential-a"
    assert first_a.request_id == f"request-a-{suffix}"
    assert first_a.request_method == "POST"
    assert first_a.request_path == "/audit-test"
    assert tenant_a.views.audit.verify_audit_chain()["valid"] is True
    assert tenant_b.views.audit.verify_audit_chain()["valid"] is True


def test_exhausted_job_sweep_appends_audit_in_same_transaction(audit_tenant_stores):
    _database_url, tenant_a, _tenant_b = audit_tenant_stores
    job_id = f"job-exhausted-{uuid.uuid4().hex}"
    tenant_a.views.jobs.save_job(
        ReviewJob(
            job_id=job_id,
            status=JobStatus.RUNNING,
            filename="expired.txt",
            attempts=3,
            max_attempts=3,
            lease_owner="worker-old",
            lease_expires_at=datetime.now(timezone.utc) - timedelta(seconds=1),
        )
    )

    assert tenant_a.views.jobs.sweep_exhausted_jobs() >= 1
    job = tenant_a.views.jobs.get_job(job_id)
    assert job is not None and job.status == JobStatus.DEAD_LETTER
    audit = next(item for item in tenant_a.views.audit.list_audit_logs(100) if item.resource_id == job_id)
    assert audit.action == "job.dead_letter"
    assert audit.actor_id == "system:worker"


def test_concurrent_appends_are_serialized_without_sequence_gaps(audit_tenant_stores):
    _database_url, tenant_a, _tenant_b = audit_tenant_stores
    suffix = uuid.uuid4().hex

    def append(index: int):
        return tenant_a.views.audit.add_audit(
            "audit.concurrent",
            "chain",
            f"{suffix}-{index}",
            {"index": index},
        )

    with ThreadPoolExecutor(max_workers=8) as executor:
        entries = list(executor.map(append, range(16)))

    sequences = sorted(entry.tenant_sequence for entry in entries)
    assert sequences == list(range(sequences[0], sequences[0] + 16))
    assert len({entry.event_hash for entry in entries}) == 16
    assert tenant_a.views.audit.verify_audit_chain()["valid"] is True


def test_database_rejects_direct_audit_mutation_and_runtime_insert(
    audit_tenant_stores,
):
    database_url, tenant_a, _tenant_b = audit_tenant_stores
    import psycopg

    entry = tenant_a.views.audit.add_audit(
        "audit.immutable", "chain", uuid.uuid4().hex, {"immutable": True}
    )

    mutation_commands = (
        ("UPDATE audit_logs SET action = 'tampered' WHERE id = %s", (entry.id,)),
        ("DELETE FROM audit_logs WHERE id = %s", (entry.id,)),
        ("TRUNCATE TABLE audit_logs", ()),
    )
    for statement, params in mutation_commands:
        with psycopg.connect(database_url) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT set_config('app.tenant_id', 'tenant-audit-chain-a', true)"
                )
                with pytest.raises(psycopg.errors.RaiseException, match="append-only"):
                    cur.execute(statement, params)

    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        with tenant_a._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO audit_logs "
                    "(tenant_id, action, resource_type, resource_id, detail, created_at) "
                    "VALUES (current_setting('app.tenant_id'), 'direct', 'chain', "
                    "'forbidden', '{}'::jsonb, now())"
                )

    assert tenant_a.views.audit.verify_audit_chain()["valid"] is True


def test_report_review_mutation_rolls_back_when_audit_append_fails(
    audit_tenant_stores,
    monkeypatch,
):
    from app.models import (
        Evidence,
        Finding,
        FindingType,
        ReviewReport,
        ReviewStatus,
        RiskLevel,
        SourceType,
    )
    from app.postgres_store import AuditWriteError
    from app.schemas import ReviewStatusUpdate
    from app.services import reports as report_service

    _database_url, tenant_a, _tenant_b = audit_tenant_stores
    report_id = f"rpt-audit-rollback-{uuid.uuid4().hex[:10]}"
    report = ReviewReport(
        report_id=report_id,
        contract_name="audit.txt",
        full_text="测试合同",
        findings=[
            Finding(
                id="f-001",
                finding_type=FindingType.RISKY_CLAUSE,
                risk_level=RiskLevel.MEDIUM,
                title="待复核",
                detail="测试风险",
                suggestion="测试建议",
                evidence=Evidence(source_type=SourceType.MANUAL),
            )
        ],
    )
    tenant_a.views.reports.save_report(report)
    try:
        monkeypatch.setattr(
            tenant_a,
            "_append_audit_with_cursor",
            lambda *_args, **_kwargs: (_ for _ in ()).throw(
                AuditWriteError("injected audit failure")
            ),
        )

        with pytest.raises(AuditWriteError, match="injected"):
            report_service.update_finding_status(
                report_id,
                "f-001",
                ReviewStatusUpdate(status=ReviewStatus.CONFIRMED),
                tenant_a,
            )

        persisted = tenant_a.views.reports.get_report(report_id)
        assert persisted is not None
        assert persisted.revision == report.revision
        assert persisted.findings[0].review_status == ReviewStatus.PENDING
    finally:
        tenant_a.views.reports.delete_report(report_id)


def test_report_creation_rolls_back_when_audit_append_fails(
    audit_tenant_stores,
    monkeypatch,
):
    from app.models import ReviewReport
    from app.postgres_store import AuditWriteError

    _database_url, tenant_a, _tenant_b = audit_tenant_stores
    report_id = f"rpt-create-audit-rollback-{uuid.uuid4().hex[:10]}"
    monkeypatch.setattr(
        tenant_a,
        "_append_audit_with_cursor",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            AuditWriteError("injected create audit failure")
        ),
    )

    with pytest.raises(AuditWriteError, match="injected create"):
        tenant_a.views.reports.save_report_with_audit(
            ReviewReport(
                report_id=report_id,
                contract_name="rollback.txt",
                full_text="测试合同",
            ),
            {
                "action": "report.create",
                "resource_type": "report",
                "resource_id": report_id,
                "detail": {},
            },
        )

    assert tenant_a.views.reports.get_report(report_id) is None
