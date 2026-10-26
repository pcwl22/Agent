"""Tests for report application services."""
from __future__ import annotations

from app.ports.views import attach_aggregate_views

import hashlib

import pytest
from fastapi.testclient import TestClient

from app import dependencies as _deps
from app.config import settings
from app.models import Evidence, Finding, FindingType, ReviewPerspective, ReviewReport, RiskLevel, RiskSummary, SourceType
from app.parser import split_clauses
from app.schemas import ClauseUpdate, ManualFindingCreate, ReviewStatusUpdate
from app.services import reports as report_service
from app.services.exceptions import ConflictError, NotFoundError, ValidationError
from app.models import ReviewStatus
from app.storage import InMemoryStore
from app.agent import ContractReviewAgent
from app.rule_artifacts import build_rule_artifact_manifest, create_rule_artifact_attestation


def test_legacy_report_metadata_is_stable_and_not_marked_as_schema_1_2():
    payload = {
        "report_id": "rpt-legacy",
        "contract_name": "legacy.txt",
        "created_at": "2025-01-02T03:04:05Z",
        "full_text": "第一条 历史合同内容。",
    }

    first = ReviewReport.model_validate(payload)
    second = ReviewReport.model_validate(payload)

    assert first.schema_version == "1.1"
    assert first.updated_at == first.created_at == second.updated_at
    assert first.current_text_sha256 == hashlib.sha256(
        payload["full_text"].encode("utf-8")
    ).hexdigest()
    assert first.source_sha256 == ""


def test_review_contract_syncs_shared_rule_revision_before_review():
    agent = ContractReviewAgent()
    snapshot = agent.rule_engine.snapshot()
    snapshot["version"] = "rules-shared-21"
    for rule in snapshot["rules"]:
        if rule.get("id") == "R-PATTERN-PAYMENT-CYCLE":
            rule["enabled"] = False

    class SharedRuleStore(InMemoryStore):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            attach_aggregate_views(self)
        def get_rule_runtime_state(self):
            return dict(snapshot, revision=21, active_version_id="rules-shared-21")

        def get_rule_version_record(self, version_id):
            manifest = build_rule_artifact_manifest(
                snapshot=snapshot,
                version_id=version_id,
                parent_version_id=None,
                base_revision=20,
                iteration_id="iter-shared-21",
                evaluation_artifact_sha256="c" * 64,
            )
            return {
                "version_id": version_id,
                "snapshot": snapshot,
                "parent_version_id": None,
                "base_revision": 20,
                "iteration_id": "iter-shared-21",
                "evaluation_artifact_sha256": "c" * 64,
                "artifact_attestation": create_rule_artifact_attestation(manifest),
            }

    store = SharedRuleStore()
    report = report_service.review_contract(
        data="甲方应在收到发票后90日内付款。".encode("utf-8"),
        filename="shared.txt",
        span_extraction=False,
        review_perspective=ReviewPerspective.NEUTRAL,
        agent=agent,
        store=store,
    )

    assert all(
        finding.evidence.rule_id != "R-PATTERN-PAYMENT-CYCLE"
        for finding in report.findings
    )
    assert getattr(agent.rule_engine, "_shared_revision", None) == 21
    assert report.rule_artifact_status == "unsigned"
    assert len(report.rule_artifact_sha256) == 64


def test_review_contract_uses_atomic_report_create_with_audit(monkeypatch):
    report = ReviewReport(
        report_id="rpt-atomic-create",
        contract_name="atomic.txt",
        full_text="第一条 测试。",
    )

    class Agent:
        def review(self, *_args, **_kwargs):
            return report

    class AtomicStore(InMemoryStore):
        def __init__(self):
            super().__init__()
            self.audit_record = None
            attach_aggregate_views(self)

        def save_report(self, _report):
            raise AssertionError("non-atomic report save must not be used")

        def save_report_with_audit(self, persisted, audit_record):
            self._reports[persisted.report_id] = persisted.model_copy(deep=True)
            self.audit_record = audit_record

    store = AtomicStore()
    monkeypatch.setattr(report_service.rule_service, "sync_rule_state", lambda *_args: 0)
    monkeypatch.setattr(report_service.canary_service, "observe_report", lambda **_kwargs: None)

    created = report_service.review_contract(
        data=b"contract",
        filename="atomic.txt",
        span_extraction=False,
        review_perspective=ReviewPerspective.NEUTRAL,
        agent=Agent(),
        store=store,
    )

    assert created.report_id == report.report_id
    assert store.views.reports.get_report(report.report_id) is not None
    assert store.audit_record["action"] == "report.create"


def test_delete_report_cleans_returned_job_payloads_after_atomic_delete(monkeypatch):
    cleaned: list[str] = []

    class Store:
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            attach_aggregate_views(self)
        def delete_report_with_jobs_and_payloads(self, report_id, **_kwargs):
            assert report_id == "rpt-cleanup"
            return True, ["payload-a.bin", "payload-b.bin"]

    monkeypatch.setattr(report_service, "delete_job_payload", cleaned.append)

    result = report_service.delete_report("rpt-cleanup", Store())

    assert result == {"status": "deleted", "report_id": "rpt-cleanup"}
    assert cleaned == ["payload-a.bin", "payload-b.bin"]


def _report(report_id: str = "rpt-service") -> ReviewReport:
    full_text = "第一条 服务内容。乙方提供系统维护。\n\n第二条 付款。甲方收到发票后90日内付款。"
    clauses = split_clauses(full_text)
    findings = [
        Finding(
            id="f-001",
            finding_type=FindingType.RISKY_CLAUSE,
            risk_level=RiskLevel.MEDIUM,
            title="付款周期过长",
            detail="测试发现。",
            suggestion="缩短付款期限。",
            clause_id=clauses[1].id,
            evidence=Evidence(source_type=SourceType.RULE, rule_id="R-PATTERN-PAYMENT-CYCLE"),
        )
    ]
    return ReviewReport(
        report_id=report_id,
        contract_name="服务合同.txt",
        full_text=full_text,
        clauses=clauses,
        findings=findings,
        summary=RiskSummary.from_findings(findings),
    )


def test_add_manual_finding_updates_summary_and_audit():
    store = InMemoryStore()
    store.views.reports.save_report(_report())

    updated = report_service.add_manual_finding(
        "rpt-service",
        ManualFindingCreate(
            title="遗漏风险",
            detail="人工补充机器未识别风险。",
            risk_level=RiskLevel.HIGH,
        ),
        store,
    )

    assert updated.summary.total == 2
    assert updated.summary.high == 1
    assert updated.findings[-1].evidence.source_type == SourceType.MANUAL
    assert store.views.audit.list_audit_logs()[0].action == "finding.manual_create"


def test_add_manual_finding_validates_required_text():
    store = InMemoryStore()
    store.views.reports.save_report(_report())

    with pytest.raises(ValidationError, match="发现标题不能为空"):
        report_service.add_manual_finding(
            "rpt-service",
            ManualFindingCreate(title=" ", detail="有说明"),
            store,
        )


def test_update_clause_marks_finding_resolved():
    store = InMemoryStore()
    report = _report()
    store.views.reports.save_report(report)
    clause_id = report.clauses[1].id

    updated = report_service.update_clause_text(
        "rpt-service",
        clause_id,
        ClauseUpdate(text="第二条 付款。甲方收到发票后30日内付款。", finding_id="f-001"),
        store,
    )

    finding = next(item for item in updated.findings if item.id == "f-001")
    assert finding.review_status == ReviewStatus.RESOLVED
    assert "30日内付款" in updated.full_text
    assert finding.metadata["modified_clause"]["clause_id"] == clause_id


def test_update_clause_preserves_unmodified_clause_and_finding_ids():
    store = InMemoryStore()
    report = _report()
    store.views.reports.save_report(report)
    finding_clause_id = report.findings[0].clause_id

    updated = report_service.update_clause_text(
        report.report_id,
        report.clauses[0].id,
        ClauseUpdate(text="第一条 服务内容。乙方提供全年系统维护。"),
        store,
    )

    assert updated.findings[0].clause_id == finding_clause_id
    assert any(clause.id == finding_clause_id for clause in updated.clauses)
    assert updated.revision == report.revision + 1


def test_update_clause_records_content_version_and_invalidates_old_automatic_findings():
    store = InMemoryStore()
    report = _report()
    target_clause_id = report.clauses[1].id
    report.source_sha256 = hashlib.sha256(report.full_text.encode("utf-8")).hexdigest()
    report.current_text_sha256 = report.source_sha256
    report.findings.append(
        Finding(
            id="f-002",
            finding_type=FindingType.AMBIGUOUS,
            risk_level=RiskLevel.LOW,
            title="付款表述需复核",
            detail="基于旧条款的自动发现。",
            suggestion="明确付款条件。",
            clause_id=target_clause_id,
            evidence=Evidence(source_type=SourceType.LLM),
        )
    )
    report.summary = RiskSummary.from_findings(report.findings)
    store.views.reports.save_report(report)

    updated = report_service.update_clause_text(
        report.report_id,
        target_clause_id,
        ClauseUpdate(
            text="第二条 付款。甲方收到发票后30日内付款。",
            finding_id="f-001",
            expected_revision=report.revision,
        ),
        store,
    )

    assert updated.source_sha256 == report.source_sha256
    assert updated.current_text_sha256 == hashlib.sha256(updated.full_text.encode("utf-8")).hexdigest()
    assert updated.updated_at > report.updated_at
    assert updated.modification_history[-1]["clause_id"] == target_clause_id
    assert updated.modification_history[-1]["revision"] == updated.revision
    stale = next(item for item in updated.findings if item.id == "f-002")
    assert stale.review_status == ReviewStatus.RESOLVED
    assert stale.metadata["invalidated_by_clause_edit"]["revision"] == updated.revision


def test_update_clause_rejects_unknown_finding_without_mutating_report():
    store = InMemoryStore()
    report = _report()
    store.views.reports.save_report(report)

    with pytest.raises(NotFoundError, match="发现项不存在"):
        report_service.update_clause_text(
            report.report_id,
            report.clauses[1].id,
            ClauseUpdate(text="第二条 新付款条款。", finding_id="missing"),
            store,
        )

    persisted = store.views.reports.get_report(report.report_id)
    assert persisted is not None
    assert persisted.full_text == report.full_text
    assert persisted.revision == report.revision


def test_report_mutation_rejects_stale_revision():
    store = InMemoryStore()
    report = _report()
    store.views.reports.save_report(report)

    report_service.update_finding_status(
        report.report_id,
        "f-001",
        ReviewStatusUpdate(
            status=ReviewStatus.CONFIRMED,
            expected_revision=report.revision,
        ),
        store,
    )

    with pytest.raises(ConflictError, match="报告已被其他操作更新"):
        report_service.update_finding_status(
            report.report_id,
            "f-001",
            ReviewStatusUpdate(
                status=ReviewStatus.DISMISSED,
                expected_revision=report.revision,
            ),
            store,
        )


def test_report_api_returns_409_for_stale_revision(monkeypatch):
    import app.api as api

    store = InMemoryStore()
    report = _report("rpt-conflict")
    store.views.reports.save_report(report)
    monkeypatch.setattr(_deps, "_store_override", store)
    monkeypatch.setattr(settings, "app_api_key", "")

    response = TestClient(api.app).patch(
        "/report/rpt-conflict/finding/f-001",
        json={"status": "confirmed", "expected_revision": report.revision - 1},
    )

    assert response.status_code == 409
    assert "报告已被其他操作更新" in response.json()["detail"]


def test_update_missing_finding_status_raises_not_found():
    store = InMemoryStore()
    store.views.reports.save_report(_report())

    with pytest.raises(NotFoundError, match="发现项不存在"):
        report_service.update_finding_status(
            "rpt-service",
            "missing",
            ReviewStatusUpdate(status=ReviewStatus.CONFIRMED),
            store,
        )
