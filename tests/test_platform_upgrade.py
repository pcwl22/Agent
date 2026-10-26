"""TDD tests for production platform upgrade."""
from __future__ import annotations

from app.ports.views import attach_aggregate_views

import os
import json
import uuid
import pytest
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi.testclient import TestClient

from app.models import (
    Clause,
    Evidence,
    Finding,
    FindingType,
    JobStatus,
    ReviewJob,
    ReviewReport,
    ReviewStatus,
    RiskLevel,
    RiskSummary,
    SourceType,
)
from app import api_state
from app.services.exceptions import ConflictError
from app import dependencies as _deps
from app.auth import ActorContext, get_actor_context
from app.config import settings
from app.services.real_sample_labels import real_sample_label_fingerprint


def _report(report_id: str = "rpt-postgres") -> ReviewReport:
    findings = [
        Finding(
            id="f-001",
            finding_type=FindingType.RISKY_CLAUSE,
            risk_level=RiskLevel.HIGH,
            title="高风险条款",
            detail="测试。",
            suggestion="修改。",
            evidence=Evidence(source_type=SourceType.RULE, rule_id="R-TEST"),
        )
    ]
    return ReviewReport(
        report_id=report_id,
        contract_name="PostgreSQL测试合同",
        full_text="正文",
        findings=findings,
        summary=RiskSummary.from_findings(findings),
    )


@dataclass
class _MemoryStore:
    reports: dict[str, ReviewReport] = field(default_factory=dict)
    jobs: dict[str, object] = field(default_factory=dict)
    logs: list[object] = field(default_factory=list)

    def save_report(self, report):
        self.reports[report.report_id] = report

    def get_report(self, report_id):
        return self.reports.get(report_id)

    def list_reports(self):
        return list(self.reports.values())

    def delete_report(self, report_id):
        return self.reports.pop(report_id, None) is not None

    def save_job(self, job):
        self.jobs[job.job_id] = job

    def get_job(self, job_id):
        return self.jobs.get(job_id)

    def add_audit(self, action, resource_type, resource_id, detail=None):
        from app.models import AuditLogEntry

        entry = AuditLogEntry(
            id=len(self.logs) + 1,
            action=action,
            resource_type=resource_type,
            resource_id=resource_id,
            detail=detail or {},
            created_at=datetime.now(timezone.utc),
        )
        self.logs.append(entry)
        return entry

    def list_audit_logs(self, limit=50):
        return list(reversed(self.logs[-limit:]))

    def __post_init__(self):
        attach_aggregate_views(self)


def test_postgres_store_roundtrip_when_database_url_available():
    database_url = os.getenv("TEST_DATABASE_URL")
    if not database_url:
        import pytest

        pytest.skip("Set TEST_DATABASE_URL to run PostgreSQL integration test")

    from app.postgres_store import PostgresStore

    store = PostgresStore(database_url)
    report = _report(f"rpt-postgres-{uuid.uuid4().hex}")
    store.views.reports.save_report(report)

    loaded = store.views.reports.get_report(report.report_id)
    assert loaded is not None
    assert loaded.report_id == report.report_id
    assert any(r.report_id == report.report_id for r in store.views.reports.list_reports())


def test_postgres_store_updates_finding_status_when_database_url_available():
    database_url = os.getenv("TEST_DATABASE_URL")
    if not database_url:
        import pytest

        pytest.skip("Set TEST_DATABASE_URL to run PostgreSQL integration test")

    from app.postgres_store import PostgresStore

    store = PostgresStore(database_url)
    report = _report(f"rpt-status-{uuid.uuid4().hex}")
    store.views.reports.save_report(report)
    report.findings[0].review_status = ReviewStatus.CONFIRMED
    assert store.views.reports.save_report_if_revision(report, expected_revision=report.revision)

    loaded = store.views.reports.get_report(report.report_id)
    assert loaded is not None
    assert loaded.findings[0].review_status == ReviewStatus.CONFIRMED


def test_postgres_new_report_conflict_never_overwrites_existing_payload():
    database_url = os.getenv("TEST_DATABASE_URL")
    if not database_url:
        pytest.skip("Set TEST_DATABASE_URL to run PostgreSQL integration test")

    from app.postgres_store import PostgresStore

    store = PostgresStore(database_url)
    report_id = f"rpt-conflict-{uuid.uuid4().hex}"
    original = _report(report_id)
    replacement = original.model_copy(update={"contract_name": "replacement.txt"})
    store.views.reports.save_report(original)

    with pytest.raises(ConflictError):
        store.views.reports.save_report(replacement)

    assert store.views.reports.get_report(report_id).contract_name == original.contract_name


def test_postgres_expired_job_owner_cannot_heartbeat_or_complete():
    database_url = os.getenv("TEST_DATABASE_URL")
    if not database_url:
        import pytest

        pytest.skip("Set TEST_DATABASE_URL to run PostgreSQL integration test")

    from app.postgres_store import PostgresStore

    store = PostgresStore(database_url)
    job_id = "job-postgres-expired-owner"
    store.views.jobs.save_job(ReviewJob(job_id=job_id, status=JobStatus.QUEUED, filename="lease.txt"))
    claimed = store.views.jobs.claim_job(job_id, "worker-a", lease_seconds=30)
    assert claimed is not None

    expired = store.views.jobs.get_job(job_id)
    assert expired is not None
    expired.lease_expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
    store.views.jobs.save_job(expired)

    assert store.views.jobs.heartbeat_job(job_id, "worker-a", lease_seconds=60) is False
    claimed.status = JobStatus.SUCCEEDED
    claimed.report_id = "rpt-postgres-expired-owner"
    claimed.lease_owner = None
    claimed.lease_expires_at = None
    assert store.views.jobs.update_job_if_owner(claimed, "worker-a") is False


def test_postgres_completes_job_and_report_in_one_transaction():
    database_url = os.getenv("TEST_DATABASE_URL")
    if not database_url:
        import pytest

        pytest.skip("Set TEST_DATABASE_URL to run PostgreSQL integration test")

    from app.postgres_store import PostgresStore

    store = PostgresStore(database_url)
    job_id = "job-postgres-atomic-success"
    report = _report("rpt-postgres-atomic-success")
    store.views.reports.delete_report(report.report_id)
    store.views.jobs.save_job(ReviewJob(job_id=job_id, status=JobStatus.QUEUED, filename="atomic.txt"))
    claimed = store.views.jobs.claim_job(job_id, "worker-atomic", lease_seconds=30)
    assert claimed is not None
    claimed.status = JobStatus.SUCCEEDED
    claimed.report_id = report.report_id
    claimed.lease_owner = None
    claimed.lease_expires_at = None

    assert store.views.reports.complete_job_with_report(claimed, report, "worker-atomic") is True
    assert store.views.reports.get_report(report.report_id) is not None
    finished = store.views.jobs.get_job(job_id)
    assert finished is not None
    assert finished.status == JobStatus.SUCCEEDED
    assert finished.report_id == report.report_id


def test_postgres_job_completion_rolls_back_report_and_status_on_error():
    database_url = os.getenv("TEST_DATABASE_URL")
    if not database_url:
        import pytest

        pytest.skip("Set TEST_DATABASE_URL to run PostgreSQL integration test")

    import pytest

    from app.postgres_store import PostgresStore

    class FailingReportStore(PostgresStore):
        def _save_report_with_cursor(self, cursor, report):
            raise RuntimeError("injected report write failure")

    store = FailingReportStore(database_url)
    job_id = "job-postgres-atomic-rollback"
    report = _report("rpt-postgres-atomic-rollback")
    store.views.reports.delete_report(report.report_id)
    store.views.jobs.save_job(ReviewJob(job_id=job_id, status=JobStatus.QUEUED, filename="rollback.txt"))
    claimed = store.views.jobs.claim_job(job_id, "worker-rollback", lease_seconds=30)
    assert claimed is not None
    claimed.status = JobStatus.SUCCEEDED
    claimed.report_id = report.report_id
    claimed.lease_owner = None
    claimed.lease_expires_at = None

    with pytest.raises(RuntimeError, match="injected report write failure"):
        store.views.reports.complete_job_with_report(claimed, report, "worker-rollback")

    assert store.views.reports.get_report(report.report_id) is None
    current = store.views.jobs.get_job(job_id)
    assert current is not None
    assert current.status == JobStatus.RUNNING
    assert current.report_id is None


def test_api_uses_store_for_report_recovery(monkeypatch):
    import app.api as api

    store = _MemoryStore()
    store.views.reports.save_report(_report("rpt-from-postgres"))
    monkeypatch.setattr(_deps, "_store_override", store)
    monkeypatch.setattr(settings, "app_api_key", "")
    client = TestClient(api.app)
    resp = client.get("/report/rpt-from-postgres")

    assert resp.status_code == 200
    assert resp.json()["report_id"] == "rpt-from-postgres"


def test_api_deletes_archived_report(monkeypatch):
    import app.api as api

    store = _MemoryStore()
    report = _report("rpt-delete")
    store.views.reports.save_report(report)
    monkeypatch.setattr(_deps, "_store_override", store)
    monkeypatch.setattr(settings, "app_api_key", "")
    store.views.reports.save_report(report)

    client = TestClient(api.app)
    resp = client.delete("/report/rpt-delete")

    assert resp.status_code == 200
    assert resp.json()["status"] == "deleted"
    assert client.get("/report/rpt-delete").status_code == 404
    assert store.views.reports.get_report("rpt-delete") is None
    assert store.logs[-1].action == "report.delete"


def test_api_ignores_process_cache_without_store_record(monkeypatch):
    import app.api as api

    store = _MemoryStore()
    monkeypatch.setattr(_deps, "_store_override", store)
    monkeypatch.setattr(settings, "app_api_key", "")

    client = TestClient(api.app)
    resp = client.delete("/report/rpt-cache-delete")

    assert resp.status_code == 404
    assert all(
        item["report_id"] != "rpt-cache-delete"
        for item in client.get("/reports").json()["items"]
    )


def test_api_updates_clause_text_and_marks_finding_resolved(monkeypatch):
    import app.api as api

    store = _MemoryStore()
    report = _report("rpt-clause-edit")
    report.full_text = "第一条 原条款内容。"
    report.clauses = [
        Clause(
            id="c-001",
            index=1,
            heading="第一条",
            text="第一条 原条款内容。",
            char_start=0,
            char_end=len("第一条 原条款内容。"),
        )
    ]
    report.findings[0].clause_id = "c-001"
    store.views.reports.save_report(report)
    monkeypatch.setattr(_deps, "_store_override", store)
    monkeypatch.setattr(settings, "app_api_key", "")
    client = TestClient(api.app)
    resp = client.patch(
        "/report/rpt-clause-edit/clause/c-001",
        json={"text": "第一条 已修改条款内容。", "finding_id": "f-001"},
    )

    assert resp.status_code == 200
    data = resp.json()
    assert "已修改条款内容" in data["full_text"]
    assert data["findings"][0]["review_status"] == "resolved"
    assert data["findings"][0]["metadata"]["modified_clause"]["old_text"] == "第一条 原条款内容。"


def test_api_appends_clause_for_missing_clause_finding(monkeypatch):
    import app.api as api

    store = _MemoryStore()
    report = _report("rpt-clause-append")
    report.full_text = "第一条 原合同内容。"
    report.clauses = [
        Clause(
            id="c-001",
            index=1,
            heading="第一条",
            text="第一条 原合同内容。",
            char_start=0,
            char_end=len("第一条 原合同内容。"),
        )
    ]
    report.findings[0].finding_type = FindingType.MISSING_CLAUSE
    report.findings[0].clause_id = None
    store.views.reports.save_report(report)
    monkeypatch.setattr(_deps, "_store_override", store)
    monkeypatch.setattr(settings, "app_api_key", "")
    client = TestClient(api.app)
    resp = client.patch(
        "/report/rpt-clause-append/clause/__append__",
        json={"text": "第二条 新增保密条款。", "finding_id": "f-001"},
    )

    assert resp.status_code == 200
    data = resp.json()
    assert "第二条 新增保密条款。" in data["full_text"]
    assert data["findings"][0]["review_status"] == "resolved"
    assert data["findings"][0]["metadata"]["modified_clause"]["clause_id"] == "__append__"


def test_api_adds_manual_finding_and_updates_summary(monkeypatch):
    import app.api as api

    store = _MemoryStore()
    report = _report("rpt-manual-finding")
    report.clauses = [
        Clause(
            id="c-001",
            index=1,
            text="甲方可随时暂停付款。",
            char_start=0,
            char_end=10,
        )
    ]
    store.views.reports.save_report(report)
    monkeypatch.setattr(_deps, "_store_override", store)
    monkeypatch.setattr(settings, "app_api_key", "")
    client = TestClient(api.app)

    resp = client.post(
        "/report/rpt-manual-finding/findings",
        json={
            "title": "人工补充付款风险",
            "detail": "审查未识别出甲方可随时暂停付款的风险。",
            "suggestion": "限定暂停付款的触发条件和通知期限。",
            "risk_level": "medium",
            "finding_type": "unfavorable",
            "clause_id": "c-001",
            "quote": "甲方可随时暂停付款",
        },
    )

    assert resp.status_code == 200
    data = resp.json()
    manual = data["findings"][-1]
    assert manual["title"] == "人工补充付款风险"
    assert manual["review_status"] == "confirmed"
    assert manual["evidence"]["source_type"] == "manual"
    assert manual["clause_id"] == "c-001"
    assert data["summary"]["total"] == 2
    assert data["summary"]["medium"] == 1
    assert store.logs[-1].action == "finding.manual_create"

    bad = client.post(
        "/report/rpt-manual-finding/findings",
        json={"title": "无效", "detail": "无效", "clause_id": "c-missing"},
    )
    assert bad.status_code == 404


def test_existing_finding_status_update_remains_available_at_manual_quota(monkeypatch):
    import app.api as api

    store = _MemoryStore()
    report = _report("rpt-manual-quota")
    store.views.reports.save_report(report)
    monkeypatch.setattr(_deps, "_store_override", store)
    monkeypatch.setattr(settings, "app_api_key", "")
    monkeypatch.setattr(settings, "max_manual_findings_per_report", 1)
    client = TestClient(api.app)

    created = client.post(
        "/report/rpt-manual-quota/findings",
        json={"title": "人工发现", "detail": "人工补充风险"},
    )
    assert created.status_code == 200, created.text
    revision = created.json()["revision"]

    updated = client.patch(
        "/report/rpt-manual-quota/finding/f-001",
        json={"status": "resolved", "expected_revision": revision},
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["findings"][0]["review_status"] == "resolved"

    quota = client.post(
        "/report/rpt-manual-quota/findings",
        json={"title": "第二个人工发现", "detail": "应被配额阻止"},
    )
    assert quota.status_code == 400
    assert quota.json()["detail"]["code"] == "manual_finding_limit_reached"

    missing = client.patch(
        "/report/rpt-manual-quota/finding/missing",
        json={"status": "resolved", "expected_revision": updated.json()["revision"]},
    )
    assert missing.status_code == 404


def test_review_job_success(monkeypatch):
    import app.api as api

    store = _MemoryStore()
    monkeypatch.setattr(_deps, "_store_override", store)
    monkeypatch.setattr(settings, "app_api_key", "")
    monkeypatch.setattr(settings, "job_run_inline", True)
    api_state.JOBS.clear()

    def fake_review(
        data: bytes,
        filename: str,
        *,
        use_span_extraction: bool = False,
        review_perspective: str = "neutral",
    ) -> ReviewReport:
        return _report("rpt-job-ok")

    monkeypatch.setattr(_deps.get_agent(), "review", fake_review)

    client = TestClient(api.app)
    resp = client.post(
        "/review-jobs",
        files={"file": ("contract.txt", b"hello", "text/plain")},
    )
    assert resp.status_code == 200
    job = resp.json()
    assert job["status"] in {"queued", "running", "succeeded"}

    # TestClient runs background tasks before response completion.
    done = client.get(f"/review-jobs/{job['job_id']}").json()
    assert done["status"] == "succeeded"
    assert done["report_id"] == "rpt-job-ok"


def test_review_job_failure(monkeypatch):
    import app.api as api

    store = _MemoryStore()
    monkeypatch.setattr(_deps, "_store_override", store)
    monkeypatch.setattr(settings, "app_api_key", "")
    monkeypatch.setattr(settings, "job_run_inline", True)
    api_state.JOBS.clear()

    def boom(
        data: bytes,
        filename: str,
        *,
        use_span_extraction: bool = False,
        review_perspective: str = "neutral",
    ):
        raise RuntimeError("bad contract")

    monkeypatch.setattr(_deps.get_agent(), "review", boom)

    client = TestClient(api.app)
    resp = client.post(
        "/review-jobs",
        files={"file": ("contract.txt", b"hello", "text/plain")},
    )
    assert resp.status_code == 200
    job = client.get(f"/review-jobs/{resp.json()['job_id']}").json()
    assert job["status"] == "queued"
    assert job["error"] is None
    assert job["last_error_code"] == "temporary_internal_error"
    assert job["next_run_at"] is not None


def test_new_endpoints_require_api_key(monkeypatch):
    import app.api as api

    monkeypatch.setattr(_deps, "_store_override", _MemoryStore())
    monkeypatch.setattr(settings, "app_api_key", "secret")
    api_state.JOBS.clear()

    client = TestClient(api.app)
    assert client.get("/audit-logs").status_code == 401
    assert client.get("/review-jobs/nope").status_code == 401
    assert client.get("/audit-logs", headers={"X-API-Key": "secret"}).status_code == 200


def test_review_endpoint_passes_span_extraction_choice(monkeypatch):
    import app.api as api

    captured = {}
    monkeypatch.setattr(_deps, "_store_override", _MemoryStore())
    monkeypatch.setattr(settings, "app_api_key", "")

    def fake_review(
        data: bytes,
        filename: str,
        *,
        use_span_extraction: bool = False,
        review_perspective: str = "neutral",
    ) -> ReviewReport:
        captured["use_span_extraction"] = use_span_extraction
        captured["review_perspective"] = review_perspective
        return _report("rpt-span-choice")

    monkeypatch.setattr(_deps.get_agent(), "review", fake_review)

    client = TestClient(api.app)
    resp = client.post(
        "/review",
        data={"span_extraction": "true", "review_perspective": "party_b"},
        files={"file": ("contract.txt", b"hello", "text/plain")},
    )

    assert resp.status_code == 200
    assert captured["use_span_extraction"] is True
    assert captured["review_perspective"] == "party_b"


def test_review_job_perspective_is_persisted_and_passed_to_agent(monkeypatch):
    import app.api as api

    store = _MemoryStore()
    captured = {}
    monkeypatch.setattr(_deps, "_store_override", store)
    monkeypatch.setattr(settings, "app_api_key", "")
    monkeypatch.setattr(settings, "job_run_inline", True)
    api_state.JOBS.clear()

    def fake_review(
        data: bytes,
        filename: str,
        *,
        use_span_extraction: bool = False,
        review_perspective: str = "neutral",
    ) -> ReviewReport:
        captured["review_perspective"] = review_perspective
        report = _report("rpt-party-a")
        report.review_perspective = review_perspective
        return report

    monkeypatch.setattr(_deps.get_agent(), "review", fake_review)

    client = TestClient(api.app)
    resp = client.post(
        "/review-jobs",
        data={"review_perspective": "party_a"},
        files={"file": ("contract.txt", b"hello", "text/plain")},
    )

    assert resp.status_code == 200
    job = client.get(f"/review-jobs/{resp.json()['job_id']}").json()
    assert job["review_perspective"] == "party_a"
    assert captured["review_perspective"] == "party_a"
    assert store.views.reports.get_report("rpt-party-a").review_perspective == "party_a"


def test_agent_infers_dedicated_contract_types():
    from app.contract_taxonomy import infer_contract_type

    assert infer_contract_type("房屋租赁合同.txt", "承租人应按月支付租金。") == ("lease", "租赁合同")
    assert infer_contract_type("劳动合同.txt", "用人单位与劳动者约定试用期和工资。") == ("labor", "劳动合同")


def test_agent_aggregates_related_findings_and_adds_rewrite_text():
    from app.agent import ContractReviewAgent

    rule = Finding(
        id="f-rule",
        finding_type=FindingType.UNFAVORABLE,
        risk_level=RiskLevel.MEDIUM,
        title="知识产权归属不利",
        detail="知识产权归甲方所有。",
        suggestion="保留使用许可权。",
        clause_id="c-001",
        evidence=Evidence(source_type=SourceType.RULE, rule_id="R-PATTERN-IP-ASSIGNMENT"),
    )
    llm = Finding(
        id="f-llm",
        finding_type=FindingType.RISKY_CLAUSE,
        risk_level=RiskLevel.HIGH,
        title="知识产权保证责任过重",
        detail="知识产权保证缺少例外。",
        suggestion="增加甲方资料导致侵权的免责。",
        clause_id="c-001",
        evidence=Evidence(source_type=SourceType.LLM, quote="保证不侵犯任何第三方知识产权"),
    )

    merged = ContractReviewAgent._merge_findings([rule], [], [llm])

    assert len(merged) == 1
    assert merged[0].risk_level == RiskLevel.HIGH
    assert merged[0].metadata["base_risk_weight"] == RiskLevel.MEDIUM.weight
    assert merged[0].metadata["rewrite_suggestion"]
    assert merged[0].metadata["aggregated_findings"][0]["title"] == "知识产权保证责任过重"


def test_rule_management_endpoints(monkeypatch):
    import app.api as api

    monkeypatch.setattr(settings, "app_api_key", "")
    client = TestClient(api.app)

    contract_types = client.get("/contract-types")
    assert contract_types.status_code == 200
    assert contract_types.json()[0] == {"value": "all", "label": "全部合同"}
    assert {"value": "lease", "label": "租赁合同"} in contract_types.json()
    assert {"value": "purchase", "label": "采购合同"} in contract_types.json()

    rules = client.get("/rules")
    assert rules.status_code == 200
    first_rule = rules.json()[0]

    disabled = client.patch(f"/rules/{first_rule['id']}", json={"enabled": False})
    assert disabled.status_code == 200
    assert disabled.json()["enabled"] is False

    enabled = client.patch(f"/rules/{first_rule['id']}", json={"enabled": True})
    assert enabled.status_code == 200
    assert enabled.json()["enabled"] is True

    test_resp = client.post("/rules/test", json={"text": "应在三十日内付款，逾期每日支付违约金。"})
    assert test_resp.status_code == 200
    assert isinstance(test_resp.json(), list)


def test_rule_version_can_be_deleted(monkeypatch, tmp_path: Path):
    from types import SimpleNamespace

    import app.api as api
    from app import dependencies
    from app.rule_engine import RuleEngine

    monkeypatch.setattr(settings, "app_api_key", "")
    (tmp_path / "patterns.yaml").write_text(
        """
version: "test"
contract_type: "测试规则"
rules:
  - id: R-DELETE-VERSION
    name: 删除版本测试
    type: pattern
    finding_type: risky_clause
    risk_level: low
    any_of: ["测试"]
    reference: "测试"
    suggestion: "测试"
""",
        encoding="utf-8",
    )
    dependencies.set_agent_override(SimpleNamespace(rule_engine=RuleEngine(tmp_path)))
    client = TestClient(api.app)

    saved = client.post("/rules/versions", json={"message": "待删除版本"})
    assert saved.status_code == 200
    version_id = saved.json()["version_id"]
    assert any(
        item["version_id"] == version_id
        for item in client.get("/rules/versions").json()["items"]
    )

    deleted = client.delete(f"/rules/versions/{version_id}")
    assert deleted.status_code == 200
    assert deleted.json() == {"status": "deleted", "version_id": version_id}
    assert all(
        item["version_id"] != version_id
        for item in client.get("/rules/versions").json()["items"]
    )
    assert client.delete(f"/rules/versions/{version_id}").status_code == 404


def test_latest_rule_version_diff_highlights_changes(monkeypatch, tmp_path: Path):
    from types import SimpleNamespace

    import app.api as api
    from app import dependencies
    from app.rule_engine import RuleEngine

    monkeypatch.setattr(settings, "app_api_key", "")
    (tmp_path / "patterns.yaml").write_text(
        """
version: "test"
contract_type: "测试规则"
rules:
  - id: R-KEEP
    name: 保留规则
    type: pattern
    finding_type: risky_clause
    risk_level: low
    any_of: ["旧模式"]
    reference: "测试"
    suggestion: "旧建议"
  - id: R-REMOVE
    name: 待删除规则
    type: pattern
    finding_type: risky_clause
    risk_level: low
    any_of: ["删除"]
    reference: "测试"
    suggestion: "删除"
""",
        encoding="utf-8",
    )
    engine = RuleEngine(tmp_path)
    dependencies.set_agent_override(SimpleNamespace(rule_engine=engine))
    client = TestClient(api.app)

    first = client.post("/rules/versions", json={"message": "base"})
    assert first.status_code == 200
    assert client.patch("/rules/R-KEEP", json={"suggestion": "新建议"}).status_code == 200
    assert client.delete("/rules/R-REMOVE").status_code == 200
    engine.rules.append(
        {
            "id": "R-ADD",
            "name": "新增规则",
            "type": "pattern",
            "finding_type": "risky_clause",
            "risk_level": "medium",
            "any_of": ["新增"],
            "reference": "测试",
            "suggestion": "新增",
        }
    )
    engine._compile_rule(engine.rules[-1])
    second = client.post("/rules/versions", json={"message": "target"})
    assert second.status_code == 200

    diff = client.get("/rules/versions/latest-diff")

    assert diff.status_code == 200
    data = diff.json()
    assert data["base_version_id"] == first.json()["version_id"]
    assert data["target_version_id"] == second.json()["version_id"]
    assert data["summary"] == {"added": 1, "removed": 1, "modified": 1}
    assert data["added"][0]["rule_id"] == "R-ADD"
    assert data["removed"][0]["rule_id"] == "R-REMOVE"
    assert data["modified"][0]["rule_id"] == "R-KEEP"
    assert "suggestion" in data["modified"][0]["fields"]


def test_rule_can_be_deleted_from_runtime(monkeypatch, tmp_path: Path):
    from types import SimpleNamespace

    import app.api as api
    from app import dependencies
    from app.rule_engine import RuleEngine

    monkeypatch.setattr(settings, "app_api_key", "")
    (tmp_path / "patterns.yaml").write_text(
        """
version: "test"
contract_type: "测试规则"
rules:
  - id: R-DELETE-ME
    name: 待删除规则
    type: pattern
    finding_type: risky_clause
    risk_level: low
    any_of: ["删除命中"]
    reference: "测试"
    suggestion: "测试"
  - id: R-KEEP-ME
    name: 保留规则
    type: pattern
    finding_type: risky_clause
    risk_level: low
    any_of: ["保留命中"]
    reference: "测试"
    suggestion: "测试"
""",
        encoding="utf-8",
    )
    engine = RuleEngine(tmp_path)
    dependencies.set_agent_override(SimpleNamespace(rule_engine=engine))
    client = TestClient(api.app)

    deleted = client.delete("/rules/R-DELETE-ME")

    assert deleted.status_code == 200
    assert deleted.json() == {"status": "deleted", "rule_id": "R-DELETE-ME"}
    rule_ids = {item["id"] for item in client.get("/rules").json()}
    assert "R-DELETE-ME" not in rule_ids
    assert "R-KEEP-ME" in rule_ids
    assert client.delete("/rules/R-DELETE-ME").status_code == 404


def test_rule_test_endpoint_respects_contract_type(monkeypatch, tmp_path: Path):
    from types import SimpleNamespace

    import app.api as api
    from app import dependencies
    from app.rule_engine import RuleEngine

    monkeypatch.setattr(settings, "app_api_key", "")
    (tmp_path / "patterns.yaml").write_text(
        """
version: "test"
contract_type: "测试规则"
rules:
  - id: R-LEASE-RENT
    name: 租金规则
    type: pattern
    finding_type: risky_clause
    risk_level: medium
    contract_types: ["lease"]
    any_of: ["租金"]
    reference: "测试"
    suggestion: "检查租金"
  - id: R-GENERAL-RENT
    name: 通用租金提示
    type: pattern
    finding_type: risky_clause
    risk_level: low
    exclude_contract_types: ["lease"]
    any_of: ["租金"]
    reference: "测试"
    suggestion: "通用检查"
""",
        encoding="utf-8",
    )
    dependencies.set_agent_override(SimpleNamespace(rule_engine=RuleEngine(tmp_path)))
    client = TestClient(api.app)

    lease_resp = client.post(
        "/rules/test",
        json={"text": "承租人应按月支付租金。", "contract_type": "lease"},
    )
    assert lease_resp.status_code == 200
    assert {item["evidence"]["rule_id"] for item in lease_resp.json()} == {"R-LEASE-RENT"}

    general_resp = client.post(
        "/rules/test",
        json={"text": "双方约定支付租金。", "contract_type": "general_commercial"},
    )
    assert general_resp.status_code == 200
    assert {item["evidence"]["rule_id"] for item in general_resp.json()} == {"R-GENERAL-RENT"}

    auto_resp = client.post(
        "/rules/test",
        json={"text": "承租人应按月支付租金。", "contract_type": "auto"},
    )
    assert auto_resp.status_code == 200
    assert {item["evidence"]["rule_id"] for item in auto_resp.json()} == {"R-LEASE-RENT"}

    bad_resp = client.post(
        "/rules/test",
        json={"text": "租金", "contract_type": "unknown_type"},
    )
    assert bad_resp.status_code == 400


def test_evaluation_summary_endpoint(monkeypatch, tmp_path: Path):
    import app.api as api
    import app.evaluation as eval_module

    monkeypatch.setattr(settings, "app_api_key", "")
    monkeypatch.setattr(eval_module, "real_samples_path", lambda: tmp_path / "real_samples.json")
    monkeypatch.setattr(eval_module, "evaluation_runs_path", lambda: tmp_path / "evaluation_runs.json")
    (tmp_path / "real_samples.json").write_text(
        json.dumps(
            [
                {
                    "sample_id": "real-dashboard-1",
                    "name": "真实样本仪表盘验证",
                    "source_label": "真实样本验证",
                    "redacted_text": "甲方应在收到发票后90日内付款。",
                    "expected_rule_ids": ["CN-PAYMENT-LONG-CYCLE"],
                    "must_not_hit": [],
                    "split": "validation",
                    "label_provenance": {
                        "policy": "complete",
                        "status": "verified",
                        "source": "manual",
                        "derived_from_prediction": False,
                        "label_fingerprint": real_sample_label_fingerprint(
                            "甲方应在收到发票后90日内付款。",
                            ["CN-PAYMENT-LONG-CYCLE"],
                            [],
                        ),
                        "labeled_by": "maker-test",
                        "labeled_at": "2026-01-01T00:00:00+00:00",
                        "verified_by": "curator-test",
                        "verified_at": "2026-01-01T00:00:00+00:00",
                    },
                    "created_at": "2026-01-01T00:00:00+00:00",
                }
            ],
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    client = TestClient(api.app)

    resp = client.get("/evaluation/summary")

    assert resp.status_code == 200
    data = resp.json()
    assert data["cases"] == 1
    assert 0 <= data["average_recall"] <= 1
    assert [result["file"] for result in data["results"]] == ["real-dashboard-1"]


def test_evaluation_preview_does_not_record_and_post_run_can_be_reset(monkeypatch, tmp_path: Path):
    import app.api as api
    import app.evaluation as eval_module

    monkeypatch.setattr(settings, "app_api_key", "")
    monkeypatch.setattr(eval_module, "evaluation_runs_path", lambda: tmp_path / "evaluation_runs.json")
    monkeypatch.setattr(eval_module, "real_samples_path", lambda: tmp_path / "real_samples.json")
    (tmp_path / "real_samples.json").write_text(
        json.dumps(
            [
                {
                    "sample_id": "real-dashboard-2",
                    "name": "真实样本趋势验证",
                    "source_label": "真实样本验证",
                    "redacted_text": "甲方有权单方调整服务范围和费用标准。",
                    "expected_rule_ids": ["CN-CHANGE-UNILATERAL"],
                    "must_not_hit": [],
                    "split": "validation",
                    "label_provenance": {
                        "policy": "complete",
                        "status": "verified",
                        "source": "manual",
                        "derived_from_prediction": False,
                        "label_fingerprint": real_sample_label_fingerprint(
                            "甲方有权单方调整服务范围和费用标准。",
                            ["CN-CHANGE-UNILATERAL"],
                            [],
                        ),
                        "labeled_by": "maker-test",
                        "labeled_at": "2026-01-01T00:00:00+00:00",
                        "verified_by": "curator-test",
                        "verified_at": "2026-01-01T00:00:00+00:00",
                    },
                    "created_at": "2026-01-01T00:00:00+00:00",
                }
            ],
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    client = TestClient(api.app)

    preview = client.get("/evaluation/summary")
    assert preview.status_code == 200
    assert preview.json()["trend"] == []
    assert not (tmp_path / "evaluation_runs.json").exists()

    recorded = client.post("/evaluation/runs")
    assert recorded.status_code == 200
    assert json.loads((tmp_path / "evaluation_runs.json").read_text(encoding="utf-8"))

    reset = client.delete("/evaluation/runs")
    assert reset.status_code == 200
    assert json.loads((tmp_path / "evaluation_runs.json").read_text(encoding="utf-8")) == []

    preview = client.get("/evaluation/summary")
    assert preview.status_code == 200
    assert preview.json()["trend"] == []
    assert json.loads((tmp_path / "evaluation_runs.json").read_text(encoding="utf-8")) == []


def test_real_samples_and_feedback_summary(monkeypatch, tmp_path: Path):
    import app.api as api
    import app.evaluation as eval_module

    store = _MemoryStore()
    report = _report("rpt-feedback")
    report.findings[0].review_status = ReviewStatus.CONFIRMED
    store.views.reports.save_report(report)
    monkeypatch.setattr(_deps, "_store_override", store)
    monkeypatch.setattr(settings, "app_api_key", "")
    monkeypatch.setattr(eval_module, "real_samples_path", lambda: tmp_path / "real_samples.json")
    maker = ActorContext(
        actor_id="maker-test",
        tenant_id="default",
        credential_id="credential-maker-test",
        roles=frozenset({"contract_reviewer"}),
        scopes=frozenset({"evaluation:write"}),
        auth_method="test",
    )
    monkeypatch.setitem(api.app.dependency_overrides, get_actor_context, lambda: maker)

    client = TestClient(api.app)
    created = client.post(
        "/evaluation/real-samples",
        json={
            "name": "真实样本",
            "text": "联系人13812345678，甲方应在收到发票后90日内付款。",
            "expected_rule_ids": ["R-PATTERN-PAYMENT-CYCLE"],
            "must_not_hit": ["R-PATTERN-UNLIMITED-LIABILITY"],
            "source_label": "pilot",
        },
    )
    assert created.status_code == 200
    assert "[手机号]" in created.json()["redacted_text"]
    assert created.json()["must_not_hit"] == ["R-PATTERN-UNLIMITED-LIABILITY"]

    curator = ActorContext(
        actor_id="curator-test",
        tenant_id="default",
        credential_id="credential-curator-test",
        roles=frozenset({"evaluation_curator"}),
        scopes=frozenset({"evaluation:read", "evaluation:verify", "evaluation:write"}),
        auth_method="test",
    )
    monkeypatch.setitem(api.app.dependency_overrides, get_actor_context, lambda: curator)
    verified = client.post(
        f"/evaluation/real-samples/{created.json()['sample_id']}/verify",
        json={
            "split": "validation",
            "expected_label_fingerprint": created.json()["label_provenance"][
                "label_fingerprint"
            ],
        },
    )
    assert verified.status_code == 200, verified.text

    summary = client.get("/evaluation/real-samples/summary")
    assert summary.status_code == 200
    assert summary.json()["cases"] == 1
    assert summary.json()["missed"] == 0
    assert summary.json()["violations"] == 0
    assert summary.json()["results"][0]["file"] == created.json()["sample_id"]

    updated = client.patch(
        f"/evaluation/real-samples/{created.json()['sample_id']}",
        json={
            "name": "真实样本-已编辑",
            "text": "联系人13900001111，乙方承担无限连带责任。",
            "expected_rule_ids": ["R-PATTERN-UNLIMITED-LIABILITY"],
            "must_not_hit": ["R-PATTERN-PAYMENT-CYCLE"],
            "source_label": "pilot-edited",
        },
    )
    assert updated.status_code == 200
    assert updated.json()["name"] == "真实样本-已编辑"
    assert updated.json()["source_label"] == "pilot-edited"
    assert "[手机号]" in updated.json()["redacted_text"]
    assert updated.json()["expected_rule_ids"] == ["R-PATTERN-UNLIMITED-LIABILITY"]
    assert updated.json()["must_not_hit"] == ["R-PATTERN-PAYMENT-CYCLE"]

    deleted = client.delete(f"/evaluation/real-samples/{created.json()['sample_id']}")
    assert deleted.status_code == 200
    assert client.get("/evaluation/real-samples").json()["items"] == []
    missing = client.delete(f"/evaluation/real-samples/{created.json()['sample_id']}")
    assert missing.status_code == 404

    feedback = client.get("/feedback/summary")
    assert feedback.status_code == 200
    assert feedback.json()["reports"] == 1
    assert feedback.json()["confirmed"] == 1


def test_feedback_summary_counts_rule_linked_hybrid_findings(monkeypatch):
    import app.api as api

    store = _MemoryStore()
    report = _report("rpt-feedback-hybrid")
    report.findings = [
        Finding(
            id="f-hybrid-confirmed",
            finding_type=FindingType.RISKY_CLAUSE,
            risk_level=RiskLevel.MEDIUM,
            title="规则与AI共同命中",
            detail="测试。",
            suggestion="修改。",
            evidence=Evidence(source_type=SourceType.HYBRID, rule_id="R-HYBRID"),
            review_status=ReviewStatus.CONFIRMED,
        ),
        Finding(
            id="f-hybrid-dismissed",
            finding_type=FindingType.RISKY_CLAUSE,
            risk_level=RiskLevel.MEDIUM,
            title="规则与AI共同命中",
            detail="测试。",
            suggestion="修改。",
            evidence=Evidence(source_type=SourceType.HYBRID, rule_id="R-HYBRID"),
            review_status=ReviewStatus.DISMISSED,
        ),
    ]
    report.summary = RiskSummary.from_findings(report.findings)
    store.views.reports.save_report(report)
    monkeypatch.setattr(_deps, "_store_override", store)
    monkeypatch.setattr(settings, "app_api_key", "")

    client = TestClient(api.app)
    summary = client.get("/feedback/summary")
    improvements = client.get("/feedback/rule-improvements")

    assert summary.status_code == 200
    assert summary.json()["rule_total"] == 2
    assert summary.json()["rule_pending"] == 0
    assert summary.json()["rule_confirmed"] == 1
    assert summary.json()["rule_dismissed"] == 1
    assert improvements.status_code == 200
    assert improvements.json()[0]["rule_id"] == "R-HYBRID"
    assert improvements.json()[0]["total"] == 2


def test_rule_improvements_rank_actionable_feedback(monkeypatch):
    import app.api as api

    store = _MemoryStore()
    noisy_report = _report("rpt-feedback-noisy")
    noisy_report.findings = [
        Finding(
            id="f-noisy-dismissed-1",
            finding_type=FindingType.RISKY_CLAUSE,
            risk_level=RiskLevel.MEDIUM,
            title="付款周期过长",
            detail="测试。",
            suggestion="修改。",
            evidence=Evidence(source_type=SourceType.RULE, rule_id="R-NOISY"),
            review_status=ReviewStatus.DISMISSED,
        ),
        Finding(
            id="f-noisy-dismissed-2",
            finding_type=FindingType.RISKY_CLAUSE,
            risk_level=RiskLevel.MEDIUM,
            title="付款周期过长",
            detail="测试。",
            suggestion="修改。",
            evidence=Evidence(source_type=SourceType.RULE, rule_id="R-NOISY"),
            review_status=ReviewStatus.DISMISSED,
        ),
        Finding(
            id="f-noisy-confirmed",
            finding_type=FindingType.RISKY_CLAUSE,
            risk_level=RiskLevel.MEDIUM,
            title="付款周期过长",
            detail="测试。",
            suggestion="修改。",
            evidence=Evidence(source_type=SourceType.RULE, rule_id="R-NOISY"),
            review_status=ReviewStatus.CONFIRMED,
        ),
    ]
    noisy_report.summary = RiskSummary.from_findings(noisy_report.findings)

    effective_report = _report("rpt-feedback-effective")
    effective_report.findings = [
        Finding(
            id="f-effective-confirmed",
            finding_type=FindingType.RISKY_CLAUSE,
            risk_level=RiskLevel.HIGH,
            title="责任上限缺失",
            detail="测试。",
            suggestion="修改。",
            evidence=Evidence(source_type=SourceType.RULE, rule_id="R-EFFECTIVE"),
            review_status=ReviewStatus.CONFIRMED,
        ),
        Finding(
            id="f-effective-resolved",
            finding_type=FindingType.RISKY_CLAUSE,
            risk_level=RiskLevel.HIGH,
            title="责任上限缺失",
            detail="测试。",
            suggestion="修改。",
            evidence=Evidence(source_type=SourceType.RULE, rule_id="R-EFFECTIVE"),
            review_status=ReviewStatus.RESOLVED,
        ),
    ]
    effective_report.summary = RiskSummary.from_findings(effective_report.findings)
    store.views.reports.save_report(noisy_report)
    store.views.reports.save_report(effective_report)
    monkeypatch.setattr(_deps, "_store_override", store)
    monkeypatch.setattr(settings, "app_api_key", "")

    client = TestClient(api.app)
    resp = client.get("/feedback/rule-improvements")

    assert resp.status_code == 200
    items = resp.json()
    assert items[0]["rule_id"] == "R-NOISY"
    assert items[0]["priority"] == "high"
    assert items[0]["action"] == "narrow"
    assert items[0]["total"] == 3
    assert items[0]["dismissed_rate"] == 0.67
    assert "收窄" in items[0]["recommendation"]
    assert items[1]["rule_id"] == "R-EFFECTIVE"
    assert items[1]["action"] == "observe"
    assert items[1]["total"] == 1
    assert items[1]["confirmed_rate"] == 1.0


def test_rule_feedback_converts_to_real_sample_and_candidate(monkeypatch, tmp_path: Path):
    import app.api as api
    import app.evaluation as eval_module

    store = _MemoryStore()
    report = _report("rpt-feedback-convert")
    report.full_text = "甲方应在收到发票后90日内付款。乙方应在3日内交付。"
    report.clauses = [
        Clause(
            id="c-001",
            index=1,
            text="甲方应在收到发票后90日内付款。",
            char_start=0,
            char_end=17,
        ),
        Clause(
            id="c-002",
            index=2,
            text="乙方应在3日内交付。",
            char_start=18,
            char_end=28,
        ),
    ]
    report.findings = [
        Finding(
            id="f-promote-1",
            finding_type=FindingType.RISKY_CLAUSE,
            risk_level=RiskLevel.MEDIUM,
            title="付款周期过长",
            detail="测试。",
            suggestion="修改。",
            clause_id="c-001",
            evidence=Evidence(source_type=SourceType.RULE, rule_id="R-FEEDBACK-PROMOTE"),
            review_status=ReviewStatus.CONFIRMED,
        ),
        Finding(
            id="f-promote-2",
            finding_type=FindingType.RISKY_CLAUSE,
            risk_level=RiskLevel.MEDIUM,
            title="付款周期过长",
            detail="测试。",
            suggestion="修改。",
            clause_id="c-001",
            evidence=Evidence(source_type=SourceType.RULE, rule_id="R-FEEDBACK-PROMOTE"),
            review_status=ReviewStatus.RESOLVED,
        ),
        Finding(
            id="f-narrow-1",
            finding_type=FindingType.RISKY_CLAUSE,
            risk_level=RiskLevel.LOW,
            title="交付周期误报",
            detail="测试。",
            suggestion="修改。",
            clause_id="c-002",
            evidence=Evidence(source_type=SourceType.RULE, rule_id="R-FEEDBACK-NARROW"),
            review_status=ReviewStatus.DISMISSED,
        ),
        Finding(
            id="f-narrow-2",
            finding_type=FindingType.RISKY_CLAUSE,
            risk_level=RiskLevel.LOW,
            title="交付周期误报",
            detail="测试。",
            suggestion="修改。",
            clause_id="c-002",
            evidence=Evidence(source_type=SourceType.RULE, rule_id="R-FEEDBACK-NARROW"),
            review_status=ReviewStatus.DISMISSED,
        ),
    ]
    report.summary = RiskSummary.from_findings(report.findings)
    store.views.reports.save_report(report)

    monkeypatch.setattr(_deps, "_store_override", store)
    monkeypatch.setattr(settings, "app_api_key", "")
    monkeypatch.setattr(eval_module, "real_samples_path", lambda: tmp_path / "real_samples.json")
    monkeypatch.setattr(eval_module, "rule_candidates_path", lambda: tmp_path / "rule_candidates.json")

    client = TestClient(api.app)
    sample_resp = client.post("/feedback/rule-improvements/R-FEEDBACK-PROMOTE/real-sample")
    assert sample_resp.status_code == 200
    sample = sample_resp.json()
    assert sample["expected_rule_ids"] == ["R-FEEDBACK-PROMOTE"]
    assert sample["must_not_hit"] == []
    assert "90日内付款" in sample["redacted_text"]

    candidate_resp = client.post("/feedback/rule-improvements/R-FEEDBACK-NARROW/rule-candidate")
    assert candidate_resp.status_code == 200
    candidate = candidate_resp.json()
    assert candidate["rule_id"] == "R-FEEDBACK-NARROW"
    assert candidate["action"] == "narrow"
    assert candidate["examples"] == ["乙方应在3日内交付。"]
    assert candidate["created_by"] == "local-development"
    assert eval_module.load_rule_candidates()[0]["candidate_id"] == candidate["candidate_id"]

    narrow_sample = client.post("/feedback/rule-improvements/R-FEEDBACK-NARROW/real-sample")
    assert narrow_sample.status_code == 200
    assert narrow_sample.json()["expected_rule_ids"] == []
    assert narrow_sample.json()["must_not_hit"] == ["R-FEEDBACK-NARROW"]


def test_rule_feedback_real_sample_requires_actionable_examples(monkeypatch, tmp_path: Path):
    import app.api as api
    import app.evaluation as eval_module

    store = _MemoryStore()
    report = _report("rpt-feedback-pending")
    report.findings[0].evidence.rule_id = "R-FEEDBACK-PENDING"
    report.findings[0].review_status = ReviewStatus.PENDING
    store.views.reports.save_report(report)

    monkeypatch.setattr(_deps, "_store_override", store)
    monkeypatch.setattr(settings, "app_api_key", "")
    monkeypatch.setattr(eval_module, "real_samples_path", lambda: tmp_path / "real_samples.json")

    client = TestClient(api.app)
    resp = client.post("/feedback/rule-improvements/R-FEEDBACK-PENDING/real-sample")

    assert resp.status_code == 400
    assert resp.json()["detail"] == "没有可沉淀的人工反馈片段"


def test_rule_candidates_endpoint_lists_generated_candidates(monkeypatch, tmp_path: Path):
    import app.api as api
    import app.evaluation as eval_module

    candidates_path = tmp_path / "rule_candidates.json"
    candidates_path.write_text(
        """
[
  {
    "candidate_id": "cand-old",
    "rule_id": "R-OLD",
    "title": "旧候选",
    "action": "observe",
    "priority": "low",
    "recommendation": "继续观察",
    "examples": [],
    "status": "open",
    "created_at": "2026-07-06T00:00:00+00:00"
  },
  {
    "candidate_id": "cand-new",
    "rule_id": "R-NEW",
    "title": "新候选",
    "action": "promote",
    "priority": "high",
    "recommendation": "沉淀样本",
    "examples": ["样例"],
    "status": "open",
    "created_at": "2026-07-06T01:00:00+00:00"
  },
  {
    "candidate_id": "cand-done",
    "rule_id": "R-DONE",
    "title": "已处理候选",
    "action": "narrow",
    "priority": "medium",
    "recommendation": "已采纳",
    "examples": ["历史样例"],
    "status": "accepted",
    "created_at": "2026-07-06T02:00:00+00:00"
  }
]
""",
        encoding="utf-8",
    )
    monkeypatch.setattr(eval_module, "rule_candidates_path", lambda: candidates_path)
    monkeypatch.setattr(settings, "app_api_key", "")

    client = TestClient(api.app)
    resp = client.get("/feedback/rule-candidates")

    assert resp.status_code == 200
    data = resp.json()["items"]
    assert [item["candidate_id"] for item in data] == ["cand-new", "cand-old"]
    assert data[0]["examples"] == ["样例"]

    history = client.get("/feedback/rule-candidates?status=all")
    assert history.status_code == 200
    assert [item["candidate_id"] for item in history.json()["items"]] == [
        "cand-done",
        "cand-new",
        "cand-old",
    ]


def test_rule_candidate_accept_is_blocked_without_mutating_rule_or_candidate(monkeypatch, tmp_path: Path):
    from types import SimpleNamespace

    import app.api as api
    import app.evaluation as eval_module
    from app.rule_engine import RuleEngine

    rules_dir = tmp_path / "rules"
    rules_dir.mkdir()
    (rules_dir / "patterns.yaml").write_text(
        """
version: "test"
contract_type: "测试规则"
rules:
  - id: R-FEEDBACK-NARROW
    name: 误报规则
    type: pattern
    finding_type: risky_clause
    risk_level: medium
    any_of: ["交付"]
    none_of: []
    reference: "测试"
    suggestion: "检查交付周期"
""",
        encoding="utf-8",
    )
    candidates_path = tmp_path / "rule_candidates.json"
    candidates_path.write_text(
        """
[
  {
    "candidate_id": "cand-narrow",
    "rule_id": "R-FEEDBACK-NARROW",
    "title": "误报规则",
    "action": "narrow",
    "priority": "high",
    "recommendation": "收窄误报",
    "examples": ["乙方应在3日内交付。"],
    "status": "open",
    "created_at": "2026-07-06T01:00:00+00:00"
  }
]
""",
        encoding="utf-8",
    )

    engine = RuleEngine(rules_dir)
    monkeypatch.setattr(_deps, "_agent_override", SimpleNamespace(rule_engine=engine))
    monkeypatch.setattr(_deps, "_store_override", _MemoryStore())
    monkeypatch.setattr(settings, "app_api_key", "")
    monkeypatch.setattr(eval_module, "rule_candidates_path", lambda: candidates_path)

    client = TestClient(api.app)
    resp = client.post("/feedback/rule-candidates/cand-narrow/accept")

    assert resp.status_code == 409
    assert "POST /iterations" in resp.json()["detail"]
    updated = {rule["id"]: rule for rule in engine.list_rules()}["R-FEEDBACK-NARROW"]
    assert updated["none_of"] == []
    assert updated["suggestion"] == "检查交付周期"
    assert eval_module.load_rule_candidates()[0]["status"] == "open"
    assert [
        item["candidate_id"]
        for item in client.get("/feedback/rule-candidates").json()["items"]
    ] == ["cand-narrow"]
    assert client.get("/feedback/rule-candidates?status=all").json()["items"][0]["candidate_id"] == "cand-narrow"


def test_rule_candidate_accept_is_fail_closed_for_unknown_candidate(monkeypatch, tmp_path: Path):
    import app.api as api
    import app.evaluation as eval_module

    candidates_path = tmp_path / "rule_candidates.json"
    candidates_path.write_text("[]", encoding="utf-8")

    monkeypatch.setattr(_deps, "_store_override", _MemoryStore())
    monkeypatch.setattr(settings, "app_api_key", "")
    monkeypatch.setattr(eval_module, "rule_candidates_path", lambda: candidates_path)

    client = TestClient(api.app)
    resp = client.post("/feedback/rule-candidates/not-found/accept")

    assert resp.status_code == 409
    assert "POST /iterations" in resp.json()["detail"]


def test_rule_candidate_reject_marks_candidate(monkeypatch, tmp_path: Path):
    import app.api as api
    import app.evaluation as eval_module

    candidates_path = tmp_path / "rule_candidates.json"
    candidates_path.write_text(
        """
[
  {
    "candidate_id": "cand-reject",
    "rule_id": "R-TEST",
    "title": "待驳回",
    "action": "observe",
    "priority": "low",
    "recommendation": "继续观察",
    "examples": [],
    "status": "open",
    "created_at": "2026-07-06T01:00:00+00:00"
  }
]
""",
        encoding="utf-8",
    )
    monkeypatch.setattr(_deps, "_store_override", _MemoryStore())
    monkeypatch.setattr(settings, "app_api_key", "")
    monkeypatch.setattr(eval_module, "rule_candidates_path", lambda: candidates_path)

    client = TestClient(api.app)
    resp = client.post("/feedback/rule-candidates/cand-reject/reject")

    assert resp.status_code == 200
    assert resp.json()["candidate"]["status"] == "rejected"
    assert eval_module.load_rule_candidates()[0]["status"] == "rejected"
    assert client.get("/feedback/rule-candidates").json()["items"] == []


def test_rule_engine_loads_rule_directory(tmp_path: Path):
    from app.parser import split_clauses
    from app.rule_engine import RuleEngine

    (tmp_path / "presence.yaml").write_text(
        """
version: "test"
contract_type: "目录规则"
rules:
  - id: R-NEED-PARTIES
    name: 缺少当事人
    type: presence
    finding_type: missing_clause
    risk_level: high
    keywords: ["甲方", "乙方"]
    reference: "测试"
    suggestion: "补充"
""",
        encoding="utf-8",
    )
    (tmp_path / "pattern.yaml").write_text(
        """
version: "test"
contract_type: "目录规则"
rules:
  - id: R-VAGUE
    name: 模糊表述
    type: pattern
    finding_type: ambiguous
    risk_level: low
    exclude_contract_types: ["lease"]
    any_of: ["尽快"]
    reference: "测试"
    suggestion: "明确时间"
  - id: R-EN-DOCUMENT-NAME
    name: English Document Name
    type: pattern
    finding_type: sensitive
    risk_level: info
    contract_types: ["technical_service"]
    any_of: ["Agreement"]
    reference: "English sample"
    suggestion: "Review document name"
""",
        encoding="utf-8",
    )

    engine = RuleEngine(tmp_path)
    findings = engine.run("请尽快交付。", split_clauses("请尽快交付。"))
    rule_ids = {f.evidence.rule_id for f in findings}
    assert rule_ids == {"R-NEED-PARTIES", "R-VAGUE"}

    listed = {rule["id"]: rule for rule in engine.list_rules()}
    assert listed["R-NEED-PARTIES"]["language"] == "zh"
    assert listed["R-NEED-PARTIES"]["display_id"] == "缺少当事人"
    assert listed["R-EN-DOCUMENT-NAME"]["language"] == "en"
    assert listed["R-EN-DOCUMENT-NAME"]["display_id"] == "EN-DOCUMENT-NAME"
    assert "lease" in listed["R-NEED-PARTIES"]["applicable_contract_types"]
    assert "lease" not in listed["R-VAGUE"]["applicable_contract_types"]
    assert listed["R-EN-DOCUMENT-NAME"]["applicable_contract_types"] == [
        "technical_service"
    ]


def test_contract_taxonomy_and_rule_metadata_are_separate_layers():
    from app.contract_taxonomy import infer_contract_type
    from app.rule_metadata import applicable_contract_types, rule_display_id

    code, label = infer_contract_type(
        "商业办公楼房屋租赁合同.txt",
        "出租人向承租人出租房屋，承租人按月支付租金。",
    )
    assert (code, label) == ("lease", "租赁合同")

    assert rule_display_id({"id": "R-PATTERN-AUTO-RENEW", "name": "自动续约条款"}) == "自动续约条款"
    assert rule_display_id({"id": "R-EN-DOCUMENT-NAME", "name": "English Document Name"}) == "EN-DOCUMENT-NAME"
    assert "lease" not in applicable_contract_types({"exclude_contract_types": ["lease"]})
    assert applicable_contract_types({"contract_types": ["technical_service"]}) == [
        "technical_service"
    ]


def test_llm_reviewer_caches_same_clause(monkeypatch):
    from app.llm_reviewer import LLMReviewer
    from app.models import Clause, LLMReviewOutput

    reviewer = LLMReviewer()
    reviewer._enabled = True
    calls = {"n": 0}

    def fake_call(messages):
        calls["n"] += 1
        return LLMReviewOutput(findings=[]), None

    monkeypatch.setattr(reviewer, "_call_and_parse", fake_call)
    clause = Clause(id="c-001", index=0, heading="第一条", text="正常条款")

    reviewer.review_clause(clause)
    reviewer.review_clause(clause)

    assert calls["n"] == 1
