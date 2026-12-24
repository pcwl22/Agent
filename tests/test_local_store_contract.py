"""Shared behavioral contracts for the local persistence adapters."""

from concurrent.futures import ThreadPoolExecutor

import pytest

from app.models import JobStatus, ReviewJob, ReviewReport
from app.storage import InMemoryStore, JsonReportStore


@pytest.fixture(params=["memory", "json"])
def store(request, tmp_path):
    return (
        InMemoryStore()
        if request.param == "memory"
        else JsonReportStore(tmp_path / "reports")
    )


def test_report_revision_prevents_stale_overwrites_and_reads_are_detached(store):
    report = ReviewReport(report_id="rpt-contract", contract_name="original.txt", full_text="正文")
    store.views.reports.save_report(report)
    loaded = store.views.reports.get_report(report.report_id)
    loaded.contract_name = "updated.txt"
    loaded.revision += 1
    assert (
        store.views.reports.get_report(report.report_id).contract_name == "original.txt"
    )
    assert store.views.reports.save_report_if_revision(loaded, report.revision)
    assert not store.views.reports.save_report_if_revision(report, report.revision)
    assert (
        store.views.reports.get_report(report.report_id).contract_name == "updated.txt"
    )


def test_only_one_worker_claims_a_job_and_non_owner_cannot_renew_or_commit(store):
    job = ReviewJob(
        job_id="job-contract", filename="contract.txt", status=JobStatus.QUEUED
    )
    store.views.jobs.save_job(job)
    with ThreadPoolExecutor(max_workers=8) as executor:
        attempts = list(
            executor.map(
                lambda index: store.views.jobs.claim_job(
                    job.job_id, f"worker-{index}", 300
                ),
                range(8),
            )
        )
    claimed = [item for item in attempts if item is not None]
    assert len(claimed) == 1
    owner = claimed[0]
    assert owner.attempts == 1
    assert not store.views.jobs.heartbeat_job(job.job_id, "not-owner", 300)
    owner.status = JobStatus.SUCCEEDED
    assert not store.views.jobs.update_job_if_owner(owner, "not-owner")
    persisted = store.views.jobs.get_job(job.job_id)
    assert persisted.status == JobStatus.RUNNING
    assert persisted.lease_owner == owner.lease_owner


def test_json_records_remain_readable_after_recreating_the_adapter(tmp_path):
    root = tmp_path / "reports"
    first = JsonReportStore(root)
    report = ReviewReport(report_id="rpt-restart", contract_name="persisted.txt", full_text="正文")
    job = ReviewJob(
        job_id="job-restart", filename="persisted.txt", status=JobStatus.QUEUED
    )
    first.views.reports.save_report(report)
    first.views.jobs.save_job(job)
    first.views.audit.add_audit("report.create", "report", report.report_id, {})

    restored = JsonReportStore(root)
    assert (
        restored.views.reports.get_report(report.report_id).model_dump()
        == report.model_dump()
    )
    assert restored.views.jobs.get_job(job.job_id).model_dump() == job.model_dump()
    assert restored.views.audit.list_audit_logs()[0].resource_id == report.report_id


def test_report_listing_skips_queue_index_and_preserves_idempotent_replay(tmp_path, caplog):
    root = tmp_path / "reports"
    store = JsonReportStore(root)
    # Report IDs from older callers need not use the current rpt- prefix.
    report = ReviewReport(report_id="legacy-custom-id", contract_name="contract.txt", full_text="正文")
    store.views.reports.save_report(report)
    job = ReviewJob(job_id="job-index", filename="contract.txt", status=JobStatus.QUEUED)
    store.views.jobs.create_job_idempotently(job, "request-key", "fingerprint")
    index = root / "job_idempotency.json"
    original_index = index.read_bytes()

    caplog.clear()
    with caplog.at_level("ERROR"):
        assert [item.report_id for item in store.views.reports.list_reports()] == [report.report_id]
    assert not caplog.records
    assert index.read_bytes() == original_index
    restored = JsonReportStore(root)
    replay, created = restored.views.jobs.create_job_idempotently(job, "request-key", "fingerprint")
    assert not created
    assert replay.job_id == job.job_id

    # Genuine report corruption must still be surfaced, rather than hidden.
    (root / "broken-report.json").write_text("{broken", encoding="utf-8")
    with caplog.at_level("ERROR"):
        assert len(store.views.reports.list_reports()) == 1
    assert "broken-report.json" in caplog.text
    assert "job_idempotency.json" not in caplog.text
