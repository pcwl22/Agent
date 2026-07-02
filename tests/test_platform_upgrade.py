"""TDD tests for production platform upgrade."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from fastapi.testclient import TestClient

from app.models import (
    Clause,
    Evidence,
    Finding,
    FindingType,
    ReviewReport,
    ReviewStatus,
    RiskLevel,
    RiskSummary,
    SourceType,
)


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


def test_postgres_store_roundtrip_when_database_url_available():
    database_url = os.getenv("TEST_DATABASE_URL")
    if not database_url:
        import pytest

        pytest.skip("Set TEST_DATABASE_URL to run PostgreSQL integration test")

    from app.postgres_store import PostgresStore

    store = PostgresStore(database_url)
    report = _report()
    store.save_report(report)

    loaded = store.get_report(report.report_id)
    assert loaded is not None
    assert loaded.report_id == report.report_id
    assert any(r.report_id == report.report_id for r in store.list_reports())


def test_postgres_store_updates_finding_status_when_database_url_available():
    database_url = os.getenv("TEST_DATABASE_URL")
    if not database_url:
        import pytest

        pytest.skip("Set TEST_DATABASE_URL to run PostgreSQL integration test")

    from app.postgres_store import PostgresStore

    store = PostgresStore(database_url)
    report = _report("rpt-status")
    store.save_report(report)
    report.findings[0].review_status = ReviewStatus.CONFIRMED
    store.save_report(report)

    loaded = store.get_report(report.report_id)
    assert loaded is not None
    assert loaded.findings[0].review_status == ReviewStatus.CONFIRMED


def test_api_uses_store_for_report_recovery(monkeypatch):
    import app.api as api

    store = _MemoryStore()
    store.save_report(_report("rpt-from-postgres"))
    monkeypatch.setattr(api, "_STORE", store)
    monkeypatch.setattr(api.settings, "app_api_key", "")
    api._REPORTS.clear()

    client = TestClient(api.app)
    resp = client.get("/report/rpt-from-postgres")

    assert resp.status_code == 200
    assert resp.json()["report_id"] == "rpt-from-postgres"


def test_review_job_success(monkeypatch):
    import app.api as api

    store = _MemoryStore()
    monkeypatch.setattr(api, "_STORE", store)
    monkeypatch.setattr(api.settings, "app_api_key", "")
    api._REPORTS.clear()
    api._JOBS.clear()

    def fake_review(data: bytes, filename: str, *, use_span_extraction: bool = False) -> ReviewReport:
        return _report("rpt-job-ok")

    monkeypatch.setattr(api._agent, "review", fake_review)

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
    monkeypatch.setattr(api, "_STORE", store)
    monkeypatch.setattr(api.settings, "app_api_key", "")
    api._JOBS.clear()

    def boom(data: bytes, filename: str, *, use_span_extraction: bool = False):
        raise RuntimeError("bad contract")

    monkeypatch.setattr(api._agent, "review", boom)

    client = TestClient(api.app)
    resp = client.post(
        "/review-jobs",
        files={"file": ("contract.txt", b"hello", "text/plain")},
    )
    assert resp.status_code == 200
    job = client.get(f"/review-jobs/{resp.json()['job_id']}").json()
    assert job["status"] == "failed"
    assert "bad contract" in job["error"]


def test_new_endpoints_require_api_key(monkeypatch):
    import app.api as api

    monkeypatch.setattr(api, "_STORE", _MemoryStore())
    monkeypatch.setattr(api.settings, "app_api_key", "secret")
    api._JOBS.clear()

    client = TestClient(api.app)
    assert client.get("/audit-logs").status_code == 401
    assert client.get("/review-jobs/nope").status_code == 401
    assert client.get("/audit-logs", headers={"X-API-Key": "secret"}).status_code == 200


def test_review_endpoint_passes_span_extraction_choice(monkeypatch):
    import app.api as api

    captured = {}
    monkeypatch.setattr(api, "_STORE", _MemoryStore())
    monkeypatch.setattr(api.settings, "app_api_key", "")
    api._REPORTS.clear()

    def fake_review(data: bytes, filename: str, *, use_span_extraction: bool = False) -> ReviewReport:
        captured["use_span_extraction"] = use_span_extraction
        return _report("rpt-span-choice")

    monkeypatch.setattr(api._agent, "review", fake_review)

    client = TestClient(api.app)
    resp = client.post(
        "/review",
        data={"span_extraction": "true"},
        files={"file": ("contract.txt", b"hello", "text/plain")},
    )

    assert resp.status_code == 200
    assert captured["use_span_extraction"] is True


def test_agent_converts_span_extraction_to_findings():
    from app.agent import ContractReviewAgent
    from app.cuad_span_extractor import CUADSpan, CUADSpanExtraction

    class FakeSpanExtractor:
        enabled = True

        def extract(self, *, context, category, question, max_context_chars=24000):
            if category != "Price Restrictions":
                return CUADSpanExtraction(category=category, has_answer=False, spans=[])
            quote = "prices may not be increased"
            return CUADSpanExtraction(
                category=category,
                has_answer=True,
                spans=[
                    CUADSpan(
                        text=quote,
                        answer_start=context.index(quote),
                        answer_end=context.index(quote) + len(quote),
                        confidence=0.9,
                        rationale="Price changes are limited.",
                    )
                ],
            )

    text = "The service prices may not be increased during the first year."
    agent = ContractReviewAgent()
    agent.span_extractor = FakeSpanExtractor()
    clauses = [Clause(id="c-001", index=1, text=text, char_start=0, char_end=len(text))]

    findings, meta = agent._run_span_extraction(text, clauses)

    assert meta["findings"] == 1
    assert findings[0].finding_type == FindingType.SPAN_EVIDENCE
    assert findings[0].evidence.source_type == SourceType.SPAN
    assert findings[0].clause_id == "c-001"
    assert findings[0].evidence.quote == "prices may not be increased"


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
    any_of: ["尽快"]
    reference: "测试"
    suggestion: "明确时间"
""",
        encoding="utf-8",
    )

    engine = RuleEngine(tmp_path)
    findings = engine.run("请尽快交付。", split_clauses("请尽快交付。"))
    rule_ids = {f.evidence.rule_id for f in findings}
    assert rule_ids == {"R-NEED-PARTIES", "R-VAGUE"}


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
