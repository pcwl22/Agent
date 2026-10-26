"""Production hardening tests: auth and persistent report storage."""
from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from app.models import (
    Evidence,
    Finding,
    FindingType,
    ReviewReport,
    RiskLevel,
    RiskSummary,
    SourceType,
)
from app.config import settings
from app.storage import JsonReportStore
from app import dependencies as _deps


def _report(report_id: str = "rpt-prod") -> ReviewReport:
    findings = [
        Finding(
            id="f-001",
            finding_type=FindingType.RISKY_CLAUSE,
            risk_level=RiskLevel.HIGH,
            title="测试风险",
            detail="用于测试持久化。",
            suggestion="无。",
            evidence=Evidence(source_type=SourceType.RULE, rule_id="R-TEST"),
        )
    ]
    return ReviewReport(
        report_id=report_id,
        contract_name="生产化测试合同",
        full_text="合同正文",
        findings=findings,
        summary=RiskSummary.from_findings(findings),
    )


def test_json_report_store_roundtrip(tmp_path: Path):
    store = JsonReportStore(tmp_path)
    report = _report()

    store.save(report)
    loaded = store.get(report.report_id)

    assert loaded is not None
    assert loaded.report_id == report.report_id
    assert loaded.summary.high == 1
    assert [r.report_id for r in store.list()] == [report.report_id]


def test_api_can_read_report_from_persistent_store(monkeypatch, tmp_path: Path):
    import app.api as api

    store = JsonReportStore(tmp_path)
    report = _report("rpt-from-disk")
    store.save(report)

    monkeypatch.setattr(_deps, "_store_override", store)
    monkeypatch.setattr(settings, "app_api_key", "")

    client = TestClient(api.app)
    resp = client.get("/report/rpt-from-disk")

    assert resp.status_code == 200
    assert resp.json()["report_id"] == "rpt-from-disk"
    assert store.views.reports.get_report("rpt-from-disk") is not None


def test_api_auth_disabled_by_default(monkeypatch):
    import app.api as api

    store = _deps.get_store()
    store.views.reports.save_report(_report("rpt-auth"))
    monkeypatch.setattr(settings, "app_api_key", "")

    client = TestClient(api.app)
    assert client.get("/report/rpt-auth").status_code == 200


def test_api_auth_required_when_configured(monkeypatch):
    import app.api as api

    store = _deps.get_store()
    store.views.reports.save_report(_report("rpt-auth"))
    monkeypatch.setattr(settings, "app_api_key", "secret")

    client = TestClient(api.app)
    assert client.get("/health").status_code == 200
    assert client.get("/report/rpt-auth").status_code == 401
    assert client.get("/report/rpt-auth", headers={"X-API-Key": "secret"}).status_code == 200
    assert client.get(
        "/report/rpt-auth",
        headers={"Authorization": "Bearer secret"},
    ).status_code == 200
