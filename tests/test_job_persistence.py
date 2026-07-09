"""异步审查任务持久化的回归测试。

覆盖建议②:任务不再只存进程内存(_JOBS dict),而是落到 store,
重启 / 多 worker / 缓存清空后仍能查到任务状态。
"""
from __future__ import annotations

from fastapi.testclient import TestClient

from app import api_state
from app import dependencies as _deps
from app.config import settings
from app.dependencies import get_store
from app.models import Evidence, Finding, FindingType, JobStatus, ReviewJob, ReviewReport, RiskLevel, RiskSummary, SourceType
from app.storage import InMemoryStore, JsonReportStore
from app.upload_utils import save_job_payload


def test_jsonstore_persists_jobs_across_restart(tmp_path):
    store = JsonReportStore(tmp_path)
    store.save_job(ReviewJob(job_id="job-x", status=JobStatus.RUNNING, filename="a.txt"))

    # 新实例 = 模拟进程重启:任务应从磁盘恢复
    reopened = JsonReportStore(tmp_path)
    loaded = reopened.get_job("job-x")
    assert loaded is not None
    assert loaded.job_id == "job-x"
    assert loaded.status == JobStatus.RUNNING


def test_jsonstore_persists_audit_log(tmp_path):
    store = JsonReportStore(tmp_path)
    store.add_audit("job.create", "job", "job-x", {"filename": "a.txt"})
    store.add_audit("report.create", "report", "rpt-1", {})

    reopened = JsonReportStore(tmp_path)
    logs = reopened.list_audit_logs()
    assert [e.action for e in logs] == ["report.create", "job.create"]  # 最新在前


def test_jsonstore_delete_jobs_for_report(tmp_path):
    store = JsonReportStore(tmp_path)
    store.save_job(ReviewJob(job_id="j1", status=JobStatus.SUCCEEDED, filename="a", report_id="rpt-1"))
    store.save_job(ReviewJob(job_id="j2", status=JobStatus.SUCCEEDED, filename="b", report_id="rpt-2"))
    assert store.delete_jobs_for_report("rpt-1") == 1
    assert store.get_job("j1") is None
    assert store.get_job("j2") is not None


def test_api_job_status_survives_memory_cache_clear(monkeypatch):
    import app.api as api

    store = InMemoryStore()
    monkeypatch.setattr(_deps, "_store_override", store)
    monkeypatch.setattr(settings, "app_api_key", "")

    store.save_job(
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


def test_api_job_status_uses_fastapi_dependency_override():
    import app.api as api

    store = InMemoryStore()
    store.save_job(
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
    store.save_job(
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
    job = store.get_job("job-recover")
    assert job is not None
    assert job.status == JobStatus.SUCCEEDED
    assert job.report_id == "rpt-recovered"
    assert captured == {
        "data": b"hello",
        "use_span_extraction": True,
        "review_perspective": "party_b",
    }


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
