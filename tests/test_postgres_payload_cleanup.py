from __future__ import annotations

import os
import uuid

import pytest

from app.models import JobStatus, ReviewJob, ReviewReport, RiskSummary


def test_report_deletion_persists_payload_cleanup_before_job_delete():
    database_url = os.getenv("TEST_DATABASE_URL")
    if not database_url:
        pytest.skip("Set TEST_DATABASE_URL to run PostgreSQL payload cleanup test")

    from app.postgres_store import PostgresStore

    suffix = uuid.uuid4().hex
    report_id = f"rpt-payload-cleanup-{suffix}"
    job_id = f"job-payload-cleanup-{suffix}"
    payload_path = f"data/reports/job_payloads/default/{job_id}.txt"
    store = PostgresStore(database_url)
    try:
        store.views.reports.save_report(
            ReviewReport(
                report_id=report_id,
                contract_name="cleanup.txt",
                contract_type="other",
                full_text="合同正文",
                clauses=[],
                findings=[],
                risk_summary=RiskSummary(),
            )
        )
        store.views.jobs.save_job(
            ReviewJob(
                job_id=job_id,
                status=JobStatus.SUCCEEDED,
                filename="cleanup.txt",
                payload_path=payload_path,
                report_id=report_id,
            )
        )

        deleted, payloads = store.views.reports.delete_report_with_jobs_and_payloads(report_id)

        assert deleted is True
        assert payloads == [payload_path]
        assert store.views.jobs.list_job_payload_cleanups() == [(job_id, payload_path)]
        assert store.views.jobs.complete_job_payload_cleanup(job_id) is True
        assert store.views.jobs.list_job_payload_cleanups() == []
    finally:
        store.close()
