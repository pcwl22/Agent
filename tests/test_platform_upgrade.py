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


def test_api_deletes_archived_report(monkeypatch):
    import app.api as api

    store = _MemoryStore()
    report = _report("rpt-delete")
    store.save_report(report)
    monkeypatch.setattr(api, "_STORE", store)
    monkeypatch.setattr(api.settings, "app_api_key", "")
    api._REPORTS[report.report_id] = report

    client = TestClient(api.app)
    resp = client.delete("/report/rpt-delete")

    assert resp.status_code == 200
    assert resp.json()["status"] == "deleted"
    assert client.get("/report/rpt-delete").status_code == 404
    assert "rpt-delete" not in api._REPORTS
    assert store.logs[-1].action == "report.delete"


def test_api_deletes_cached_report_without_store_record(monkeypatch):
    import app.api as api

    store = _MemoryStore()
    report = _report("rpt-cache-delete")
    monkeypatch.setattr(api, "_STORE", store)
    monkeypatch.setattr(api.settings, "app_api_key", "")
    api._REPORTS[report.report_id] = report
    api._DELETED_REPORT_IDS.discard(report.report_id)

    client = TestClient(api.app)
    resp = client.delete("/report/rpt-cache-delete")

    assert resp.status_code == 200
    assert resp.json()["status"] == "deleted"
    assert "rpt-cache-delete" not in api._REPORTS
    assert all(item["report_id"] != "rpt-cache-delete" for item in client.get("/reports").json())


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
    store.save_report(report)
    monkeypatch.setattr(api, "_STORE", store)
    monkeypatch.setattr(api.settings, "app_api_key", "")
    api._REPORTS.clear()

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
    store.save_report(report)
    monkeypatch.setattr(api, "_STORE", store)
    monkeypatch.setattr(api.settings, "app_api_key", "")
    api._REPORTS.clear()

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


def test_agent_infers_dedicated_contract_types():
    from app.agent import _infer_contract_type

    assert _infer_contract_type("房屋租赁合同.txt", "承租人应按月支付租金。") == ("lease", "租赁合同")
    assert _infer_contract_type("劳动合同.txt", "用人单位与劳动者约定试用期和工资。") == ("labor", "劳动合同")


def test_agent_suppresses_low_confidence_span_findings(monkeypatch):
    from app.agent import ContractReviewAgent
    from app.cuad_span_extractor import CUADSpan, CUADSpanExtraction
    import app.agent as agent_module

    class FakeSpanExtractor:
        enabled = True

        def extract(self, *, context, category, question, max_context_chars=24000):
            quote = "prices may not be increased"
            return CUADSpanExtraction(
                category=category,
                has_answer=True,
                spans=[
                    CUADSpan(
                        text=quote,
                        answer_start=context.index(quote),
                        answer_end=context.index(quote) + len(quote),
                        confidence=0.1,
                        rationale="Low confidence.",
                    )
                ],
            )

    monkeypatch.setattr(agent_module.settings, "span_extraction_min_confidence", 0.35)
    text = "The service prices may not be increased during the first year."
    agent = ContractReviewAgent()
    agent.span_extractor = FakeSpanExtractor()
    clauses = [Clause(id="c-001", index=1, text=text, char_start=0, char_end=len(text))]

    findings, meta = agent._run_span_extraction(text, clauses)

    assert findings == []
    assert meta["suppressed_low_confidence"] == 4


def test_agent_aggregates_related_findings_and_adds_rewrite_text():
    from app.agent import ContractReviewAgent

    rule = Finding(
        id="f-rule",
        finding_type=FindingType.UNFAVORABLE,
        risk_level=RiskLevel.HIGH,
        title="知识产权归属不利",
        detail="知识产权归甲方所有。",
        suggestion="保留使用许可权。",
        clause_id="c-001",
        evidence=Evidence(source_type=SourceType.RULE, rule_id="R-PATTERN-IP-ASSIGNMENT"),
    )
    llm = Finding(
        id="f-llm",
        finding_type=FindingType.RISKY_CLAUSE,
        risk_level=RiskLevel.MEDIUM,
        title="知识产权保证责任过重",
        detail="知识产权保证缺少例外。",
        suggestion="增加甲方资料导致侵权的免责。",
        clause_id="c-001",
        evidence=Evidence(source_type=SourceType.LLM, quote="保证不侵犯任何第三方知识产权"),
    )

    merged = ContractReviewAgent._merge_findings([rule], [], [llm])

    assert len(merged) == 1
    assert merged[0].metadata["rewrite_suggestion"]
    assert merged[0].metadata["aggregated_findings"][0]["title"] == "知识产权保证责任过重"


def test_rule_management_endpoints(monkeypatch):
    import app.api as api

    monkeypatch.setattr(api.settings, "app_api_key", "")
    client = TestClient(api.app)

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


def test_evaluation_summary_endpoint(monkeypatch):
    import app.api as api

    monkeypatch.setattr(api.settings, "app_api_key", "")
    client = TestClient(api.app)

    resp = client.get("/evaluation/summary")

    assert resp.status_code == 200
    data = resp.json()
    assert data["cases"] >= 1
    assert 0 <= data["average_recall"] <= 1
    assert "results" in data


def test_real_samples_and_feedback_summary(monkeypatch, tmp_path: Path):
    import app.api as api

    store = _MemoryStore()
    report = _report("rpt-feedback")
    report.findings[0].review_status = ReviewStatus.CONFIRMED
    store.save_report(report)
    monkeypatch.setattr(api, "_STORE", store)
    monkeypatch.setattr(api.settings, "app_api_key", "")
    monkeypatch.setattr(api, "_real_samples_path", lambda: tmp_path / "real_samples.json")

    client = TestClient(api.app)
    created = client.post(
        "/evaluation/real-samples",
        json={
            "name": "真实样本",
            "text": "联系人13812345678，甲方应在收到发票后90日内付款。",
            "expected_rule_ids": ["R-PATTERN-PAYMENT-CYCLE"],
            "must_not_hit": [],
            "source_label": "pilot",
        },
    )
    assert created.status_code == 200
    assert "[手机号]" in created.json()["redacted_text"]

    summary = client.get("/evaluation/real-samples/summary")
    assert summary.status_code == 200
    assert summary.json()["cases"] == 1
    assert summary.json()["missed"] == 0

    feedback = client.get("/feedback/summary")
    assert feedback.status_code == 200
    assert feedback.json()["reports"] == 1
    assert feedback.json()["confirmed"] == 1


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
