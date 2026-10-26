"""异步审查任务持久化的回归测试。

覆盖建议②:任务不再只存进程内存(_JOBS dict),而是落到 store,
重启 / 多 worker / 缓存清空后仍能查到任务状态。
"""
from __future__ import annotations

from app.ports.views import attach_aggregate_views

import threading
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app import api_state
from app import dependencies as _deps
from app.config import settings
from app.dependencies import get_store
from app.models import Evidence, Finding, FindingType, JobStatus, ReviewJob, ReviewReport, RiskLevel, RiskSummary, SourceType
from app.postgres_store import AuditWriteError
from app.storage import InMemoryStore, JsonReportStore
from app.upload_utils import UploadedContract, read_job_payload, save_job_payload


def test_enqueue_persistence_failure_removes_new_payload(monkeypatch, tmp_path):
    from app.routers.jobs import _persist_review_job
    from app.models import ReviewPerspective

    class FailingStore(InMemoryStore):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            attach_aggregate_views(self)
        tenant_id = "default"

        def save_job(self, job):
            raise RuntimeError("database unavailable")

    monkeypatch.setattr(settings, "report_store_dir", str(tmp_path))

    with pytest.raises(RuntimeError, match="database unavailable"):
        _persist_review_job(
            UploadedContract("contract.txt", b"contract body", ".txt"),
            False,
            ReviewPerspective.NEUTRAL,
            None,
            FailingStore(),
        )

    assert list(tmp_path.rglob("*.txt")) == []


def test_enqueue_atomic_audit_failure_returns_503_and_removes_payload(monkeypatch, tmp_path):
    from app.models import ReviewPerspective
    from app.routers.jobs import _persist_review_job

    class AtomicFailureStore(InMemoryStore):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            attach_aggregate_views(self)
        tenant_id = "default"

        def create_job_with_audit(self, _job, _audit):
            raise AuditWriteError("injected audit failure")

    monkeypatch.setattr(settings, "report_store_dir", str(tmp_path))

    with pytest.raises(HTTPException) as exc_info:
        _persist_review_job(
            UploadedContract("contract.txt", b"contract body", ".txt"),
            False,
            ReviewPerspective.NEUTRAL,
            None,
            AtomicFailureStore(),
        )

    assert exc_info.value.status_code == 503
    assert list(tmp_path.rglob("*.txt")) == []


def test_dead_letter_job_can_be_deleted_with_its_payload(monkeypatch, tmp_path):
    import app.api as api

    store = InMemoryStore()
    monkeypatch.setattr(_deps, "_store_override", store)
    monkeypatch.setattr(settings, "app_api_key", "")
    monkeypatch.setattr(settings, "report_store_dir", str(tmp_path))
    payload = save_job_payload("job-delete-dead", "contract.txt", b"contract")
    job = ReviewJob(
        job_id="job-delete-dead",
        status=JobStatus.DEAD_LETTER,
        filename="contract.txt",
        payload_path=str(payload),
    )
    store.views.jobs.save_job(job)
    api_state.JOBS[job.job_id] = job

    response = TestClient(api.app).delete(f"/review-jobs/{job.job_id}")

    assert response.status_code == 200
    assert store.views.jobs.get_job(job.job_id) is None
    assert not payload.exists()
    assert job.job_id not in api_state.JOBS


def test_terminal_job_read_does_not_retain_process_cache(monkeypatch):
    import app.api as api

    store = InMemoryStore()
    monkeypatch.setattr(_deps, "_store_override", store)
    monkeypatch.setattr(settings, "app_api_key", "")
    job = ReviewJob(
        job_id="job-terminal-cache",
        status=JobStatus.SUCCEEDED,
        filename="contract.txt",
        report_id="rpt-terminal",
    )
    store.views.jobs.save_job(job)

    response = TestClient(api.app).get(f"/review-jobs/{job.job_id}")

    assert response.status_code == 200
    assert job.job_id not in api_state.JOBS


def test_worker_purges_expired_dead_letter_job_and_payload(monkeypatch, tmp_path):
    from app.routers.jobs import run_queued_jobs_once

    store = InMemoryStore()
    monkeypatch.setattr(settings, "job_dead_letter_retention_days", 30)
    monkeypatch.setattr(settings, "report_store_dir", str(tmp_path))
    payload = save_job_payload("job-expired-dead", "contract.txt", b"contract")
    store.views.jobs.save_job(
        ReviewJob(
            job_id="job-expired-dead",
            status=JobStatus.DEAD_LETTER,
            filename="contract.txt",
            payload_path=str(payload),
            dead_lettered_at=datetime.now(timezone.utc) - timedelta(days=31),
        )
    )

    assert run_queued_jobs_once(limit=0, store=store, agent=object()) == 0
    assert store.views.jobs.get_job("job-expired-dead") is None
    assert not payload.exists()


def test_worker_prefers_atomic_dead_letter_purge_with_audit(monkeypatch, tmp_path):
    from app.routers.jobs import run_queued_jobs_once

    class AtomicStore(InMemoryStore):
        def __init__(self):
            super().__init__()
            self.audit_template = None
            attach_aggregate_views(self)

        def purge_expired_dead_letter_jobs_with_audit(self, before, audit_template):
            self.audit_template = audit_template
            return [("job-atomic-purge", None)]

    store = AtomicStore()
    monkeypatch.setattr(settings, "job_dead_letter_retention_days", 30)
    monkeypatch.setattr(settings, "report_store_dir", str(tmp_path))

    assert run_queued_jobs_once(limit=0, store=store, agent=object()) == 0
    assert store.audit_template["action"] == "job.retention_purged"
    assert store.audit_template["resource_type"] == "job"


def test_jsonstore_persists_jobs_across_restart(tmp_path):
    store = JsonReportStore(tmp_path)
    store.views.jobs.save_job(ReviewJob(job_id="job-x", status=JobStatus.RUNNING, filename="a.txt"))

    # 新实例 = 模拟进程重启:任务应从磁盘恢复
    reopened = JsonReportStore(tmp_path)
    loaded = reopened.views.jobs.get_job("job-x")
    assert loaded is not None
    assert loaded.job_id == "job-x"
    assert loaded.status == JobStatus.RUNNING


def test_jsonstore_persists_audit_log(tmp_path):
    store = JsonReportStore(tmp_path)
    store.views.audit.add_audit("job.create", "job", "job-x", {"filename": "a.txt"})
    store.views.audit.add_audit("report.create", "report", "rpt-1", {})

    reopened = JsonReportStore(tmp_path)
    logs = reopened.views.audit.list_audit_logs()
    assert [e.action for e in logs] == ["report.create", "job.create"]  # 最新在前


def test_jsonstore_delete_jobs_for_report(tmp_path):
    store = JsonReportStore(tmp_path)
    store.views.jobs.save_job(ReviewJob(job_id="j1", status=JobStatus.SUCCEEDED, filename="a", report_id="rpt-1"))
    store.views.jobs.save_job(ReviewJob(job_id="j2", status=JobStatus.SUCCEEDED, filename="b", report_id="rpt-2"))
    assert store.views.reports.delete_jobs_for_report("rpt-1") == 1
    assert store.views.jobs.get_job("j1") is None
    assert store.views.jobs.get_job("j2") is not None


def test_inmemory_job_claim_prevents_duplicate_and_reclaims_expired_lease():
    store = InMemoryStore()
    store.views.jobs.save_job(ReviewJob(job_id="job-claim", status=JobStatus.QUEUED, filename="claim.txt"))

    first = store.views.jobs.claim_job("job-claim", "worker-a", lease_seconds=60)
    duplicate = store.views.jobs.claim_job("job-claim", "worker-b", lease_seconds=60)

    assert first is not None
    assert first.attempts == 1
    assert first.lease_owner == "worker-a"
    assert duplicate is None

    expired = store.views.jobs.get_job("job-claim")
    assert expired is not None
    expired.lease_expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
    store.views.jobs.save_job(expired)

    reclaimed = store.views.jobs.claim_job("job-claim", "worker-b", lease_seconds=60)
    assert reclaimed is not None
    assert reclaimed.attempts == 2
    assert reclaimed.lease_owner == "worker-b"


@pytest.mark.parametrize("store_kind", ["memory", "json"])
def test_job_heartbeat_requires_owner_and_extends_lease(tmp_path, store_kind):
    store = InMemoryStore() if store_kind == "memory" else JsonReportStore(tmp_path)
    store.views.jobs.save_job(ReviewJob(job_id="job-heartbeat", status=JobStatus.QUEUED, filename="a.txt"))
    claimed = store.views.jobs.claim_job("job-heartbeat", "worker-a", lease_seconds=30)
    assert claimed is not None
    old_expiry = claimed.lease_expires_at

    assert store.views.jobs.heartbeat_job("job-heartbeat", "worker-b", lease_seconds=60) is False
    assert store.views.jobs.heartbeat_job("job-heartbeat", "worker-a", lease_seconds=60) is True

    renewed = store.views.jobs.get_job("job-heartbeat")
    assert renewed is not None
    assert renewed.lease_owner == "worker-a"
    assert renewed.heartbeat_at is not None
    assert old_expiry is not None
    assert renewed.lease_expires_at is not None
    assert renewed.lease_expires_at > old_expiry


@pytest.mark.parametrize("store_kind", ["memory", "json"])
def test_expired_owner_cannot_heartbeat_or_complete_job(tmp_path, store_kind):
    store = InMemoryStore() if store_kind == "memory" else JsonReportStore(tmp_path)
    store.views.jobs.save_job(ReviewJob(job_id="job-expired", status=JobStatus.QUEUED, filename="a.txt"))
    claimed = store.views.jobs.claim_job("job-expired", "worker-a", lease_seconds=30)
    assert claimed is not None

    expired = store.views.jobs.get_job("job-expired")
    assert expired is not None
    expired.lease_expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
    store.views.jobs.save_job(expired)

    assert store.views.jobs.heartbeat_job("job-expired", "worker-a", lease_seconds=60) is False
    claimed.status = JobStatus.SUCCEEDED
    claimed.report_id = "rpt-expired"
    claimed.lease_owner = None
    claimed.lease_expires_at = None
    assert store.views.jobs.update_job_if_owner(claimed, "worker-a") is False


@pytest.mark.parametrize("store_kind", ["memory", "json"])
def test_stale_worker_cannot_complete_reclaimed_job(tmp_path, store_kind):
    store = InMemoryStore() if store_kind == "memory" else JsonReportStore(tmp_path)
    store.views.jobs.save_job(ReviewJob(job_id="job-stale", status=JobStatus.QUEUED, filename="a.txt"))
    stale = store.views.jobs.claim_job("job-stale", "worker-a", lease_seconds=30)
    assert stale is not None

    expired = store.views.jobs.get_job("job-stale")
    assert expired is not None
    expired.lease_expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
    store.views.jobs.save_job(expired)
    replacement = store.views.jobs.claim_job("job-stale", "worker-b", lease_seconds=30)
    assert replacement is not None

    stale.status = JobStatus.SUCCEEDED
    stale.report_id = "rpt-stale"
    stale.lease_owner = None
    stale.lease_expires_at = None
    assert store.views.jobs.update_job_if_owner(stale, "worker-a") is False

    current = store.views.jobs.get_job("job-stale")
    assert current is not None
    assert current.status == JobStatus.RUNNING
    assert current.lease_owner == "worker-b"
    assert current.report_id is None


def test_api_job_status_survives_memory_cache_clear(monkeypatch):
    import app.api as api

    store = InMemoryStore()
    monkeypatch.setattr(_deps, "_store_override", store)
    monkeypatch.setattr(settings, "app_api_key", "")

    store.views.jobs.save_job(
        ReviewJob(
            job_id="job-mem",
            status=JobStatus.SUCCEEDED,
            filename="c.txt",
            report_id="rpt-1",
        )
    )
    api_state.JOBS.clear()  # 模拟重启 / 另一个 worker:内存 cache 里没有

    client = TestClient(api.app)
    resp = client.get("/review-jobs/job-mem")

    assert resp.status_code == 200
    assert resp.json()["status"] == "succeeded"
    assert resp.json()["report_id"] == "rpt-1"


def test_api_job_status_prefers_persisted_worker_state_over_stale_cache(monkeypatch):
    import app.api as api

    store = InMemoryStore()
    monkeypatch.setattr(_deps, "_store_override", store)
    monkeypatch.setattr(settings, "app_api_key", "")
    cached = ReviewJob(job_id="job-stale-cache", status=JobStatus.QUEUED, filename="c.txt")
    api_state.JOBS[cached.job_id] = cached
    persisted = cached.model_copy(deep=True)
    persisted.status = JobStatus.SUCCEEDED
    persisted.report_id = "rpt-worker"
    store.views.jobs.save_job(persisted)

    response = TestClient(api.app).get("/review-jobs/job-stale-cache")

    assert response.status_code == 200
    assert response.json()["status"] == "succeeded"
    assert response.json()["report_id"] == "rpt-worker"


def test_api_job_status_does_not_return_cache_when_persisted_job_is_missing(monkeypatch):
    import app.api as api

    store = InMemoryStore()
    monkeypatch.setattr(_deps, "_store_override", store)
    monkeypatch.setattr(settings, "app_api_key", "")
    api_state.JOBS["job-ghost"] = ReviewJob(
        job_id="job-ghost",
        status=JobStatus.QUEUED,
        filename="ghost.txt",
    )

    response = TestClient(api.app).get("/review-jobs/job-ghost")

    assert response.status_code == 404
    assert "job-ghost" not in api_state.JOBS


def test_review_job_can_be_enqueue_only_for_dedicated_worker(monkeypatch, tmp_path):
    import app.api as api

    store = InMemoryStore()
    monkeypatch.setattr(_deps, "_store_override", store)
    monkeypatch.setattr(settings, "app_api_key", "")
    monkeypatch.setattr(settings, "report_store_dir", str(tmp_path))
    assert hasattr(settings, "job_run_inline")
    monkeypatch.setattr(settings, "job_run_inline", False)

    def should_not_run(*_args, **_kwargs):
        raise AssertionError("API process must not execute enqueue-only jobs")

    monkeypatch.setattr(_deps.get_agent(), "review", should_not_run)
    response = TestClient(api.app).post(
        "/review-jobs",
        files={"file": ("contract.txt", "合同正文".encode("utf-8"), "text/plain")},
    )

    assert response.status_code == 200
    assert response.json()["status"] == "queued"
    persisted = store.views.jobs.get_job(response.json()["job_id"])
    assert persisted is not None
    assert persisted.status == JobStatus.QUEUED


def test_api_job_status_uses_fastapi_dependency_override():
    import app.api as api

    store = InMemoryStore()
    store.views.jobs.save_job(
        ReviewJob(
            job_id="job-di",
            status=JobStatus.SUCCEEDED,
            filename="d.txt",
            report_id="rpt-di",
        )
    )
    api_state.JOBS.clear()
    api.app.dependency_overrides[get_store] = lambda: store
    try:
        client = TestClient(api.app)
        resp = client.get("/review-jobs/job-di")
    finally:
        api.app.dependency_overrides.pop(get_store, None)

    assert resp.status_code == 200
    assert resp.json()["report_id"] == "rpt-di"


def test_persisted_payload_job_can_be_recovered_by_worker(monkeypatch, tmp_path):
    from app.routers.jobs import run_queued_jobs_once

    store = InMemoryStore()
    monkeypatch.setattr(_deps, "_store_override", store)
    monkeypatch.setattr(settings, "report_store_dir", str(tmp_path))

    payload_path = save_job_payload("job-recover", "recover.txt", b"hello")
    store.views.jobs.save_job(
        ReviewJob(
            job_id="job-recover",
            status=JobStatus.QUEUED,
            filename="recover.txt",
            payload_path=str(payload_path),
            use_span_extraction=True,
            review_perspective="party_b",
        )
    )
    api_state.JOBS.clear()

    captured = {}

    def fake_review(
        data: bytes,
        filename: str,
        *,
        use_span_extraction: bool = False,
        review_perspective: str = "neutral",
    ) -> ReviewReport:
        captured["data"] = data
        captured["use_span_extraction"] = use_span_extraction
        captured["review_perspective"] = review_perspective
        findings = [
            Finding(
                id="f-001",
                finding_type=FindingType.RISKY_CLAUSE,
                risk_level=RiskLevel.HIGH,
                title="测试风险",
                detail="用于测试任务恢复。",
                suggestion="无。",
                evidence=Evidence(source_type=SourceType.RULE, rule_id="R-TEST"),
            )
        ]
        return ReviewReport(
            report_id="rpt-recovered",
            contract_name="恢复测试合同",
            full_text="合同正文",
            findings=findings,
            summary=RiskSummary.from_findings(findings),
        )

    monkeypatch.setattr(_deps.get_agent(), "review", fake_review)

    assert run_queued_jobs_once() == 1
    job = store.views.jobs.get_job("job-recover")
    assert job is not None
    assert job.status == JobStatus.SUCCEEDED
    assert job.report_id == "rpt-recovered"
    assert captured == {
        "data": b"hello",
        "use_span_extraction": True,
        "review_perspective": "party_b",
    }


def test_run_review_job_heartbeats_while_review_is_running(monkeypatch, tmp_path):
    from app.routers.jobs import run_review_job

    class RecordingStore(InMemoryStore):
        def __init__(self):
            super().__init__()
            self.heartbeat_seen = threading.Event()
            attach_aggregate_views(self)

        def heartbeat_job(self, job_id, worker_id, lease_seconds=300):
            renewed = super()._heartbeat_job(job_id, worker_id, lease_seconds)
            if renewed:
                self.heartbeat_seen.set()
            return renewed

    store = RecordingStore()
    monkeypatch.setattr(settings, "report_store_dir", str(tmp_path))
    payload_path = save_job_payload("job-heartbeat-run", "heartbeat.txt", b"hello")
    store.views.jobs.save_job(
        ReviewJob(
            job_id="job-heartbeat-run",
            status=JobStatus.QUEUED,
            filename="heartbeat.txt",
            payload_path=str(payload_path),
        )
    )

    class SlowAgent:
        def review(self, *_args, **_kwargs):
            assert store.heartbeat_seen.wait(timeout=2)
            return ReviewReport(
                report_id="rpt-heartbeat",
                contract_name="heartbeat",
                full_text="hello",
            )

    run_review_job(
        "job-heartbeat-run",
        None,
        "heartbeat.txt",
        store=store,
        agent=SlowAgent(),
    )

    finished = store.views.jobs.get_job("job-heartbeat-run")
    assert finished is not None
    assert finished.status == JobStatus.SUCCEEDED
    assert finished.report_id == "rpt-heartbeat"
    assert finished.lease_owner is None


def test_run_review_job_masks_internal_failure_details(monkeypatch, tmp_path):
    from app.routers.jobs import run_review_job

    store = InMemoryStore()
    monkeypatch.setattr(settings, "report_store_dir", str(tmp_path))
    payload_path = save_job_payload("job-fail", "fail.txt", b"hello")
    store.views.jobs.save_job(
        ReviewJob(
            job_id="job-fail",
            status=JobStatus.QUEUED,
            filename="fail.txt",
            payload_path=str(payload_path),
        )
    )

    class FailingAgent:
        def review(self, *_args, **_kwargs):
            raise RuntimeError("secret-provider-token")

    run_review_job("job-fail", None, "fail.txt", store=store, agent=FailingAgent())

    failed = store.views.jobs.get_job("job-fail")
    assert failed is not None
    assert failed.status == JobStatus.QUEUED
    assert failed.error is None
    assert failed.last_error_code == "temporary_internal_error"
    assert payload_path.exists()
    failed_audit = next(
        entry for entry in store.views.audit.list_audit_logs() if entry.action == "job.retry_scheduled"
    )
    assert "secret-provider-token" not in str(failed_audit.detail)


def test_atomic_completion_audit_failure_requeues_job_immediately(monkeypatch, tmp_path):
    from app.postgres_store import AuditWriteError
    from app.routers.jobs import run_review_job

    class AuditFailingStore(InMemoryStore):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            attach_aggregate_views(self)
        def complete_job_with_report_and_audit(self, *_args, **_kwargs):
            raise AuditWriteError("injected completion audit failure")

    store = AuditFailingStore()
    monkeypatch.setattr(settings, "report_store_dir", str(tmp_path))
    payload_path = save_job_payload("job-audit-fail", "audit.txt", b"hello")
    store.views.jobs.save_job(
        ReviewJob(
            job_id="job-audit-fail",
            status=JobStatus.QUEUED,
            filename="audit.txt",
            payload_path=str(payload_path),
        )
    )

    class SuccessfulAgent:
        def review(self, *_args, **_kwargs):
            return ReviewReport(
                report_id="rpt-audit-fail",
                contract_name="audit",
                full_text="hello",
            )

    run_review_job(
        "job-audit-fail",
        None,
        "audit.txt",
        store=store,
        agent=SuccessfulAgent(),
    )

    persisted = store.views.jobs.get_job("job-audit-fail")
    assert persisted is not None
    assert persisted.status == JobStatus.QUEUED
    assert persisted.next_run_at is not None
    assert store.views.reports.get_report("rpt-audit-fail") is None


def test_run_review_job_removes_report_when_final_owner_update_fails(monkeypatch, tmp_path):
    from app.routers.jobs import run_review_job

    class LostOwnerStore(InMemoryStore):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            attach_aggregate_views(self)
        def update_job_if_owner(self, job, worker_id):
            return False

    store = LostOwnerStore()
    monkeypatch.setattr(settings, "report_store_dir", str(tmp_path))
    payload_path = save_job_payload("job-lost-owner", "lost.txt", b"hello")
    store.views.jobs.save_job(
        ReviewJob(
            job_id="job-lost-owner",
            status=JobStatus.QUEUED,
            filename="lost.txt",
            payload_path=str(payload_path),
        )
    )

    class SuccessfulAgent:
        def review(self, *_args, **_kwargs):
            return ReviewReport(
                report_id="rpt-lost-owner",
                contract_name="lost",
                full_text="hello",
            )

    run_review_job("job-lost-owner", None, "lost.txt", store=store, agent=SuccessfulAgent())

    assert store.views.reports.get_report("rpt-lost-owner") is None
    assert payload_path.exists()


def test_run_review_job_removes_report_when_final_owner_update_raises(monkeypatch, tmp_path):
    from app.routers.jobs import run_review_job

    class UnavailableStore(InMemoryStore):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            attach_aggregate_views(self)
        def update_job_if_owner(self, job, worker_id):
            raise RuntimeError("database unavailable")

    store = UnavailableStore()
    monkeypatch.setattr(settings, "report_store_dir", str(tmp_path))
    payload_path = save_job_payload("job-store-error", "store-error.txt", b"hello")
    store.views.jobs.save_job(
        ReviewJob(
            job_id="job-store-error",
            status=JobStatus.QUEUED,
            filename="store-error.txt",
            payload_path=str(payload_path),
        )
    )

    class SuccessfulAgent:
        def review(self, *_args, **_kwargs):
            return ReviewReport(
                report_id="rpt-store-error",
                contract_name="store-error",
                full_text="hello",
            )

    run_review_job("job-store-error", None, "store-error.txt", store=store, agent=SuccessfulAgent())

    assert store.views.reports.get_report("rpt-store-error") is None
    assert payload_path.exists()
    current = store.views.jobs.get_job("job-store-error")
    assert current is not None
    assert current.status == JobStatus.RUNNING


def test_payload_cleanup_failure_does_not_change_successful_job(monkeypatch, tmp_path):
    import app.services.job_execution as jobs_router

    store = InMemoryStore()
    monkeypatch.setattr(settings, "report_store_dir", str(tmp_path))
    payload_path = save_job_payload("job-cleanup-warning", "cleanup.txt", b"hello")
    store.views.jobs.save_job(
        ReviewJob(
            job_id="job-cleanup-warning",
            status=JobStatus.QUEUED,
            filename="cleanup.txt",
            payload_path=str(payload_path),
        )
    )
    monkeypatch.setattr(
        jobs_router,
        "delete_job_payload",
        lambda _path: (_ for _ in ()).throw(OSError("locked")),
    )

    class SuccessfulAgent:
        def review(self, *_args, **_kwargs):
            return ReviewReport(
                report_id="rpt-cleanup-warning",
                contract_name="cleanup",
                full_text="hello",
            )

    jobs_router.run_review_job(
        "job-cleanup-warning",
        None,
        "cleanup.txt",
        store=store,
        agent=SuccessfulAgent(),
    )

    finished = store.views.jobs.get_job("job-cleanup-warning")
    assert finished is not None
    assert finished.status == JobStatus.SUCCEEDED
    assert any(entry.action == "job.succeeded" for entry in store.views.audit.list_audit_logs())


def test_worker_reconciles_terminal_payloads_after_cleanup_failure(tmp_path):
    from app.routers.jobs import _reconcile_terminal_job_payloads

    payload = save_job_payload("job-reconcile", "contract.txt", b"contract")

    class Store:
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            attach_aggregate_views(self)
        def list_terminal_job_payloads(self, limit):
            assert limit == 100
            return [("job-reconcile", str(payload))]

    assert payload.exists()
    assert _reconcile_terminal_job_payloads(Store()) == 1
    assert not payload.exists()


def test_worker_reconciliation_advances_past_old_missing_payloads(tmp_path):
    from app.routers.jobs import _reconcile_terminal_job_payloads

    store = InMemoryStore()
    now = datetime.now(timezone.utc)
    for index in range(101):
        payload = tmp_path / f"payload-{index}.txt"
        if index == 100:
            payload.write_text("contract", encoding="utf-8")
        store.views.jobs.save_job(
            ReviewJob(
                job_id=f"job-cleanup-{index}",
                status=JobStatus.SUCCEEDED,
                filename="contract.txt",
                payload_path=str(payload),
                created_at=now + timedelta(seconds=index),
                updated_at=now + timedelta(seconds=index),
            )
        )

    assert _reconcile_terminal_job_payloads(store, limit=100) == 100
    assert tmp_path.joinpath("payload-100.txt").exists()
    assert _reconcile_terminal_job_payloads(store, limit=100) == 1
    assert not tmp_path.joinpath("payload-100.txt").exists()
    assert all(job.payload_path is None for job in store.views.jobs.list_jobs())


def test_report_delete_enqueues_payload_cleanup_for_file_retry(tmp_path):
    from app.models import ReviewReport
    from app.services import reports as report_service

    store = InMemoryStore()
    report = ReviewReport(
        report_id="rpt-cleanup-queue",
        contract_name="contract.txt",
        contract_type="general_commercial",
        full_text="合同正文",
        clauses=[],
        findings=[],
        risk_summary=RiskSummary(),
    )
    payload = tmp_path / "queued-payload.txt"
    payload.write_text("contract", encoding="utf-8")
    store.views.reports.save_report(report)
    store.views.jobs.save_job(
        ReviewJob(
            job_id="job-report-cleanup",
            status=JobStatus.SUCCEEDED,
            filename="contract.txt",
            payload_path=str(payload),
            report_id=report.report_id,
        )
    )

    result = report_service.delete_report(report.report_id, store)

    assert result["status"] == "deleted"
    assert store.views.jobs.list_job_payload_cleanups() == [
        ("job-report-cleanup", str(payload))
    ]


def test_worker_cli_once_honors_limit_and_poll_seconds(monkeypatch):
    from app import worker

    calls = []
    root_store = object()
    monkeypatch.setattr(settings, "worker_tenant_ids", "default")
    monkeypatch.setattr(worker, "get_store", lambda: root_store)
    monkeypatch.setattr(worker, "get_agent_for_tenant", lambda tenant_id: f"agent:{tenant_id}")
    monkeypatch.setattr(
        worker,
        "run_queued_jobs_once",
        lambda limit, **kwargs: calls.append((limit, kwargs)) or 0,
    )

    assert worker.main(["--once", "--limit", "3", "--poll-seconds", "0.01"]) == 0
    assert len(calls) == 1
    assert calls[0][0] == 3
    assert calls[0][1]["worker_id"].startswith("worker-")
    assert calls[0][1]["store"] is root_store
    assert calls[0][1]["agent"] == "agent:default"


def test_worker_polls_each_configured_tenant_with_bound_store_and_agent(monkeypatch):
    from app import worker

    # This unit test supplies an in-memory tenant-aware root store.  The
    # production guard normally requires DATABASE_URL for multiple tenants,
    # but no database connection is involved here; provide a non-empty
    # placeholder so the test remains hermetic in CI environments without a
    # deployment .env file.
    monkeypatch.setattr(settings, "database_url", "postgresql://unit-test")

    assert worker._worker_id_for_tenant(
        "worker-base", "tenant-a"
    ) == worker._worker_id_for_tenant("worker-base", "tenant-a")

    class TenantStore:
        def __init__(self, tenant_id):
            self.tenant_id = tenant_id
            self.closed = False

        def close(self):
            self.closed = True

    class RootStore:
        def __init__(self):
            self.bound = []

        def for_tenant(self, tenant_id):
            store = TenantStore(tenant_id)
            self.bound.append(store)
            return store

    root = RootStore()
    calls = []
    monkeypatch.setattr(settings, "worker_tenant_ids", "tenant-a, tenant-b")
    monkeypatch.setattr(worker, "get_store", lambda: root)
    monkeypatch.setattr(worker, "get_agent_for_tenant", lambda tenant_id: f"agent:{tenant_id}")
    monkeypatch.setattr(
        worker,
        "run_queued_jobs_once",
        lambda limit, **kwargs: calls.append((limit, kwargs)) or 0,
    )

    assert worker.main(["--once", "--limit", "2"]) == 0

    assert [call[1]["store"].tenant_id for call in calls] == ["tenant-a", "tenant-b"]
    assert [call[1]["agent"] for call in calls] == ["agent:tenant-a", "agent:tenant-b"]
    worker_ids = [call[1]["worker_id"] for call in calls]
    assert len(set(worker_ids)) == 2
    assert all(worker_id.startswith("worker-") for worker_id in worker_ids)
    assert all(store.closed for store in root.bound)


def test_worker_rejects_non_default_tenant_on_legacy_shared_store(monkeypatch):
    from app import worker

    monkeypatch.setattr(settings, "worker_tenant_ids", "tenant-a")
    monkeypatch.setattr(worker, "get_store", lambda: object())
    monkeypatch.setattr(
        worker,
        "run_queued_jobs_once",
        lambda *_args, **_kwargs: pytest.fail("worker must fail before claiming jobs"),
    )

    with pytest.raises(RuntimeError, match="tenant-aware store"):
        worker.main(["--once"])


def test_job_payloads_are_tenant_namespaced_and_legacy_paths_remain_readable(
    monkeypatch,
    tmp_path,
):
    monkeypatch.setattr(settings, "report_store_dir", str(tmp_path))

    tenant_path = save_job_payload(
        "job-tenant",
        "contract.txt",
        b"tenant payload",
        tenant_id="tenant-a",
    )
    escaped_path = save_job_payload(
        "job-escaped",
        "contract.txt",
        b"escaped payload",
        tenant_id="../../tenant-a",
    )
    legacy_path = tmp_path / "job_payloads" / "legacy.txt"
    legacy_path.parent.mkdir(parents=True, exist_ok=True)
    legacy_path.write_bytes(b"legacy payload")

    assert tenant_path.parent == tmp_path / "job_payloads" / "tenant-a"
    assert escaped_path.resolve().is_relative_to((tmp_path / "job_payloads").resolve())
    assert escaped_path.parent != tenant_path.parent
    assert read_job_payload(tenant_path) == b"tenant payload"
    assert read_job_payload(legacy_path) == b"legacy payload"


def test_worker_does_not_preclaim_jobs_waiting_for_sequential_execution(monkeypatch, tmp_path):
    from app.routers.jobs import run_queued_jobs_once

    store = InMemoryStore()
    monkeypatch.setattr(settings, "report_store_dir", str(tmp_path))
    for job_id in ("job-first", "job-second"):
        payload_path = save_job_payload(job_id, f"{job_id}.txt", job_id.encode())
        store.views.jobs.save_job(
            ReviewJob(
                job_id=job_id,
                status=JobStatus.QUEUED,
                filename=f"{job_id}.txt",
                payload_path=str(payload_path),
            )
        )

    observed = {}

    class SequentialAgent:
        def review(self, _data, filename, **_kwargs):
            if filename == "job-first.txt":
                second = store.views.jobs.get_job("job-second")
                assert second is not None
                observed["second_status"] = second.status
            return ReviewReport(
                report_id=f"rpt-{filename}",
                contract_name=filename,
                full_text="hello",
            )

    assert run_queued_jobs_once(
        limit=2,
        store=store,
        agent=SequentialAgent(),
        worker_id="worker-sequential",
    ) == 2
    assert observed["second_status"] == JobStatus.QUEUED


def test_review_job_rejects_oversized_upload(monkeypatch):
    import app.api as api

    monkeypatch.setattr(settings, "app_api_key", "")
    monkeypatch.setattr(settings, "max_upload_mb", 0)

    client = TestClient(api.app)
    resp = client.post(
        "/review-jobs",
        files={"file": ("contract.txt", b"x", "text/plain")},
    )

    assert resp.status_code == 413
