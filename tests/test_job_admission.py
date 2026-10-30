"""Tenant admission must survive concurrency, retries and persistence failures."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
import uuid

import pytest
from fastapi.testclient import TestClient

from app.auth import ActorContext
from app.config import settings
from app.contract_records import ContractRecord
from app.models import JobStatus, ReviewPerspective
from app.ports.errors import AuditWriteError
from app.services.exceptions import (
    ConflictError,
    JobAdmissionUnavailableError,
    JobCapacityError,
)
from app.services.review_jobs import persist_review_job, retry_dead_letter_job
from app.storage import InMemoryStore, JsonReportStore
from app.upload_utils import UploadedContract


@pytest.fixture(params=["memory", "json", "postgres"])
def admission_store(request, tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "job_tenant_max_inflight", 1)
    monkeypatch.setattr(settings, "job_run_inline", False)
    monkeypatch.setattr(settings, "report_store_dir", str(tmp_path / "payloads"))
    if request.param == "memory":
        yield InMemoryStore()
    elif request.param == "json":
        yield JsonReportStore(tmp_path / "store")
    else:
        url = os.getenv("TEST_DATABASE_URL")
        if not url:
            pytest.skip("Set TEST_DATABASE_URL for real admission concurrency")
        import psycopg
        from app.postgres_store import PostgresStore

        tenant = "admission-" + uuid.uuid4().hex[:12]
        with psycopg.connect(url) as conn:
            conn.execute(
                "INSERT INTO tenants (tenant_id, display_name) VALUES (%s, %s)",
                (tenant, tenant),
            )
        root = PostgresStore(url, pool_min_size=1, pool_max_size=8)
        store = root.for_tenant(tenant)
        try:
            yield store
        finally:
            store.close()
            root.close()


def submit(store, key=None, data=b"synthetic contract", **kwargs):
    return persist_review_job(
        UploadedContract("synthetic.txt", data, ".txt"),
        False,
        ReviewPerspective.NEUTRAL,
        key,
        store,
        **kwargs,
    )


def actor(store):
    return ActorContext(
        actor_id="operator",
        tenant_id=getattr(store, "tenant_id", "default"),
        roles=frozenset({"automation"}),
        scopes=frozenset({"contract:review"}),
        auth_method="api_key",
    )


def payloads():
    return list(Path(settings.report_store_dir).rglob("*.txt"))


def terminal(store, job, status=JobStatus.FAILED):
    claimed = store.views.jobs.claim_job(job.job_id, "test-owner", 60)
    assert claimed is not None
    claimed.status = status
    claimed.lease_owner = None
    claimed.lease_expires_at = None
    if status == JobStatus.DEAD_LETTER:
        claimed.dead_lettered_at = datetime.now(timezone.utc)
    assert store.views.jobs.update_job_if_owner(claimed, "test-owner")
    return store.views.jobs.get_job(job.job_id)


def test_concurrent_distinct_requests_do_not_exceed_tenant_cap(
    admission_store, monkeypatch
):
    monkeypatch.setattr(settings, "job_tenant_max_inflight", 3)

    def send(index):
        try:
            return submit(admission_store, f"request-{index}")[0].job_id
        except JobCapacityError:
            return None

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(send, range(16)))
    assert len([r for r in results if r is not None]) == 3
    assert len(admission_store.views.jobs.list_jobs()) == len(payloads()) == 3
    assert (
        len(
            [
                a
                for a in admission_store.views.audit.list_audit_logs(100)
                if a.action == "job.create"
            ]
        )
        == 3
    )


def test_concurrent_idempotent_replay_precedes_capacity_check(admission_store):
    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(
            pool.map(lambda _: submit(admission_store, "same-intent"), range(12))
        )
    assert len({job.job_id for job, _ in results}) == 1
    assert sum(created for _, created in results) == 1
    assert len(payloads()) == 1
    with pytest.raises(ConflictError):
        submit(admission_store, "same-intent", data=b"different request")
    with pytest.raises(JobCapacityError):
        submit(admission_store, "new-intent")
    if isinstance(admission_store, JsonReportStore):
        restarted = JsonReportStore(admission_store.root)
        assert submit(restarted, "same-intent")[1] is False
        with pytest.raises(JobCapacityError):
            submit(restarted, "new-intent")


def test_backoff_and_expired_lease_remain_inflight_until_terminal(admission_store):
    job, _ = submit(admission_store)
    job.next_run_at = datetime.now(timezone.utc) + timedelta(hours=1)
    admission_store.views.jobs.save_job(job)
    with pytest.raises(JobCapacityError):
        submit(admission_store)
    job.next_run_at = datetime.now(timezone.utc) - timedelta(seconds=1)
    admission_store.views.jobs.save_job(job)
    claimed = admission_store.views.jobs.claim_job(job.job_id, "crashed", 60)
    claimed.lease_expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
    admission_store.views.jobs.save_job(claimed)
    with pytest.raises(JobCapacityError):
        submit(admission_store)
    terminal(admission_store, job)
    assert submit(admission_store)[1]
    assert len(admission_store.views.jobs.list_jobs("queued")) == 1


def test_automatic_retry_does_not_release_or_double_charge(admission_store):
    job, _ = submit(admission_store)
    claimed = admission_store.views.jobs.claim_job(job.job_id, "owner", 60)
    claimed.status = JobStatus.QUEUED
    claimed.lease_owner = claimed.lease_expires_at = None
    claimed.next_run_at = datetime.now(timezone.utc) + timedelta(seconds=60)
    assert admission_store.views.jobs.update_job_if_owner(claimed, "owner")
    with pytest.raises(JobCapacityError):
        submit(admission_store)
    assert len(admission_store.views.jobs.list_jobs()) == 1


def test_dead_letter_requeue_consumes_capacity_and_rejection_keeps_cycle(
    admission_store,
):
    job, _ = submit(admission_store, "dead-original")
    dead = terminal(admission_store, job, JobStatus.DEAD_LETTER)
    blocker, _ = submit(admission_store, "blocker")
    with pytest.raises(JobCapacityError):
        retry_dead_letter_job(dead.job_id, admission_store, actor(admission_store))
    after = admission_store.views.jobs.get_job(dead.job_id)
    assert after.model_dump() == dead.model_dump()
    terminal(admission_store, blocker)
    requeued = retry_dead_letter_job(
        dead.job_id, admission_store, actor(admission_store)
    )
    assert requeued.status == JobStatus.QUEUED and requeued.cycle_attempts == 0
    assert requeued.max_attempts == dead.attempts + settings.job_max_attempts
    with pytest.raises(JobCapacityError):
        submit(admission_store)


def test_new_admission_and_manual_requeue_share_one_capacity_lock(admission_store):
    job, _ = submit(admission_store)
    dead = terminal(admission_store, job, JobStatus.DEAD_LETTER)

    def attempt(kind):
        try:
            if kind == "requeue":
                return retry_dead_letter_job(
                    dead.job_id, admission_store, actor(admission_store)
                ).job_id
            return submit(admission_store, "new")[0].job_id
        except JobCapacityError:
            return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(attempt, ["requeue", "create"]))
    assert sum(r is not None for r in results) == 1
    assert len(admission_store.views.jobs.list_jobs("queued")) == 1


def test_audit_failure_rolls_back_job_key_link_and_capacity(
    admission_store, monkeypatch, tmp_path
):
    contract = ContractRecord(
        contract_id=str(uuid.uuid4()),
        tenant_id=getattr(admission_store, "tenant_id", "default"),
        user_id="operator",
        filename="synthetic.txt",
        file_path=str(tmp_path / "uploaded.txt"),
        sha256="a" * 64,
    )
    admission_store.views.contracts.create_contract(contract)
    method = (
        "_append_audit_record_with_cursor"
        if hasattr(admission_store, "_connect")
        else "_add_audit"
    )
    original = getattr(admission_store, method)

    def fail(*args, **kwargs):
        original(*args, **kwargs)
        raise AuditWriteError("injected after audit append")

    with monkeypatch.context() as patch:
        patch.setattr(admission_store, method, fail)
        with pytest.raises(AuditWriteError):
            submit(admission_store, "rolled-back", contract_id=contract.contract_id)
    assert admission_store.views.jobs.list_jobs() == []
    assert admission_store.views.audit.list_audit_logs(100) == []
    assert (
        admission_store.views.contracts.get_latest_contract_task(contract.contract_id)
        is None
    )
    assert payloads() == []
    accepted, created = submit(
        admission_store, "rolled-back", contract_id=contract.contract_id
    )
    assert (
        created
        and admission_store.views.contracts.get_contract_for_task(accepted.job_id)
        == contract.contract_id
    )


def test_manual_requeue_audit_failure_keeps_dead_letter_and_free_slot(
    admission_store, monkeypatch
):
    job, _ = submit(admission_store)
    dead = terminal(admission_store, job, JobStatus.DEAD_LETTER)
    method = (
        "_append_audit_record_with_cursor"
        if hasattr(admission_store, "_connect")
        else "_add_audit"
    )
    with monkeypatch.context() as patch:
        patch.setattr(
            admission_store,
            method,
            lambda *args: (_ for _ in ()).throw(AuditWriteError("unavailable")),
        )
        with pytest.raises(AuditWriteError):
            retry_dead_letter_job(dead.job_id, admission_store, actor(admission_store))
    assert (
        admission_store.views.jobs.get_job(dead.job_id).model_dump()
        == dead.model_dump()
    )
    assert submit(admission_store)[1]


def test_payload_move_failure_leaves_no_job_key_or_temporary_file(
    admission_store, monkeypatch
):
    original = Path.replace

    def fail_move(path, target):
        if "job_payloads" in str(path):
            raise OSError("injected disk failure")
        return original(path, target)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "replace", fail_move)
        with pytest.raises(OSError):
            submit(admission_store, "disk-failure")
    assert admission_store.views.jobs.list_jobs() == []
    assert not list(Path(settings.report_store_dir).rglob("*.tmp"))
    assert submit(admission_store, "disk-failure")[1]


def test_exhausted_crashed_job_releases_capacity_only_after_sweep(admission_store):
    job, _ = submit(admission_store)
    claimed = admission_store.views.jobs.claim_job(job.job_id, "crashed", 60)
    claimed.attempts = claimed.max_attempts
    claimed.lease_expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
    admission_store.views.jobs.save_job(claimed)
    with pytest.raises(JobCapacityError):
        submit(admission_store)
    assert admission_store.views.jobs.sweep_exhausted_jobs() == 1
    assert submit(admission_store)[1]


def test_enabled_admission_fails_closed_for_legacy_store(tmp_path, monkeypatch):
    from types import SimpleNamespace

    monkeypatch.setattr(settings, "job_tenant_max_inflight", 1)
    monkeypatch.setattr(settings, "report_store_dir", str(tmp_path))
    store = SimpleNamespace(views=SimpleNamespace(jobs=SimpleNamespace()))
    with pytest.raises(JobAdmissionUnavailableError):
        submit(store)
    assert list(tmp_path.rglob("*")) == []


def test_disabling_limit_preserves_legacy_admission_and_replays(
    admission_store, monkeypatch
):
    original, _ = submit(admission_store, "kept-intent")
    monkeypatch.setattr(settings, "job_tenant_max_inflight", 0)
    replay, created = submit(admission_store, "kept-intent")
    assert replay.job_id == original.job_id and not created
    for index in range(3):
        assert submit(admission_store, f"unlimited-{index}")[1]
    assert len(admission_store.views.jobs.list_jobs()) == 4


def test_postgres_capacity_and_advisory_lock_are_tenant_local(admission_store):
    if not hasattr(admission_store, "_connect"):
        pytest.skip("RLS and cross-process locking require PostgreSQL")
    import psycopg

    tenant = "other-admission-" + uuid.uuid4().hex[:10]
    with psycopg.connect(os.environ["TEST_DATABASE_URL"]) as conn:
        conn.execute(
            "INSERT INTO tenants (tenant_id, display_name) VALUES (%s, %s)",
            (tenant, tenant),
        )
    other = admission_store.for_tenant(tenant)
    try:
        first, _ = submit(admission_store, "same-key")
        with admission_store._connect() as conn, conn.cursor() as cur:
            admission_store._lock_job_admission(cur)
            with ThreadPoolExecutor(max_workers=1) as pool:
                second, created = pool.submit(submit, other, "same-key").result(
                    timeout=5
                )
        assert created and first.job_id != second.job_id
        assert other.views.jobs.get_job(first.job_id) is None
        assert admission_store.views.jobs.get_job(second.job_id) is None
        assert submit(other, "same-key")[0].job_id == second.job_id
        with pytest.raises(JobCapacityError):
            submit(other, "other-new-key")
    finally:
        other.close()


def test_http_quota_replay_retry_hint_and_uploaded_contract_survive(
    monkeypatch, tmp_path
):
    from app.api import app
    from app.dependencies import get_store

    monkeypatch.setattr(settings, "job_tenant_max_inflight", 1)
    monkeypatch.setattr(settings, "job_run_inline", False)
    monkeypatch.setattr(settings, "report_store_dir", str(tmp_path / "reports"))
    monkeypatch.setattr(settings, "contract_store_dir", str(tmp_path / "contracts"))
    with TestClient(app) as client:
        first = client.post(
            "/review-jobs",
            files={"file": ("a.txt", b"contract", "text/plain")},
            headers={"Idempotency-Key": "full"},
        )
        assert first.status_code == 200
        replay = client.post(
            "/review-jobs",
            files={"file": ("a.txt", b"contract", "text/plain")},
            headers={"Idempotency-Key": "full"},
        )
        assert replay.json()["job_id"] == first.json()["job_id"]
        uploaded = client.post(
            "/contracts/upload", files={"file": ("saved.txt", b"saved", "text/plain")}
        ).json()
        url = f"/contracts/{uploaded['contract_id']}/review"
        rejected = client.post(
            url,
            headers={
                "Idempotency-Key": "contract-intent",
                "Origin": "http://localhost:5173",
            },
        )
        assert rejected.status_code == 429
        assert rejected.json()["code"] == "job_queue_full"
        assert rejected.headers["retry-after"] == "5"
        assert (
            "retry-after"
            in rejected.headers.get("access-control-expose-headers", "").lower()
        )
        assert rejected.headers["x-request-id"]
        store = get_store()
        assert store.views.contracts.get_contract(uploaded["contract_id"]) is not None
        assert len(payloads()) == 1
        terminal(store, store.views.jobs.get_job(first.json()["job_id"]))
        accepted = client.post(url, headers={"Idempotency-Key": "contract-intent"})
        assert accepted.status_code == 202
        assert (
            client.post(url, headers={"Idempotency-Key": "contract-intent"}).json()[
                "task_id"
            ]
            == accepted.json()["task_id"]
        )
        assert (
            client.post(
                url + "?review_perspective=party_a",
                headers={"Idempotency-Key": "contract-intent"},
            ).status_code
            == 409
        )
