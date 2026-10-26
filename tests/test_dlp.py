"""SDD/TDD contract for feedback-iteration data-loss prevention."""
from __future__ import annotations

from app.ports.views import attach_aggregate_views

import json
import re
from datetime import datetime, timezone

from fastapi.testclient import TestClient

from app import dependencies as deps
from app.api_helpers import audit
from app.auth import ActorContext
from app.config import settings
from app.models import (
    AuditLogEntry,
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
from app.schemas import RuleCandidateItem


CANARY_VALUES = (
    "张三",
    "11010519491231002X",
    "6228480402564890018",
    "91350211M000100Y43",
    "13812345678",
    "zhangsan@example.com",
    "9876543210123456",
    "北京星海科技有限公司",
    "北京市朝阳区建国路88号",
)
CANARY_CLAUSE = (
    "联系人姓名：张三，手机号：13812345678，邮箱：zhangsan@example.com；"
    "身份证号：11010519491231002X，银行卡：6228480402564890018；"
    "公司名称：北京星海科技有限公司，统一社会信用代码：91350211M000100Y43；"
    "收款账号：9876543210123456，合同金额：人民币128000.50元；"
    "注册地址：北京市朝阳区建国路88号。甲方应在收到发票后90日内付款。"
)


class DlpStore:
    def __init__(self, report: ReviewReport | None = None) -> None:
        self.reports = [report] if report else []
        self.candidates: list[dict] = []
        self.samples: list[dict] = []
        self.logs: list[AuditLogEntry] = []
        attach_aggregate_views(self)

    def list_reports(self):
        return list(self.reports)

    def create_rule_candidate(self, candidate: dict):
        self.candidates.append(dict(candidate))
        return dict(candidate)

    def list_rule_candidates(self, status: str = "all"):
        if status == "all":
            return list(self.candidates)
        return [item for item in self.candidates if item.get("status") == status]

    def create_real_sample(self, sample: dict):
        self.samples.append(dict(sample))
        return dict(sample)

    def list_real_samples(self):
        return list(self.samples)

    def add_audit(self, action, resource_type, resource_id, detail=None):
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


def _feedback_report() -> ReviewReport:
    findings = [
        Finding(
            id=f"f-dlp-{index}",
            finding_type=FindingType.RISKY_CLAUSE,
            risk_level=RiskLevel.MEDIUM,
            title="付款周期过长",
            detail="测试。",
            suggestion="修改。",
            clause_id="c-001",
            evidence=Evidence(source_type=SourceType.RULE, rule_id="R-DLP-CANARY"),
            review_status=ReviewStatus.CONFIRMED,
        )
        for index in range(3)
    ]
    return ReviewReport(
        report_id="rpt-dlp-canary",
        contract_name="DLP canary合同",
        full_text=CANARY_CLAUSE,
        clauses=[Clause(id="c-001", index=1, text=CANARY_CLAUSE)],
        findings=findings,
        summary=RiskSummary.from_findings(findings),
    )


def _assert_no_canary(payload) -> None:
    serialized = json.dumps(payload, ensure_ascii=False, default=str)
    for value in CANARY_VALUES:
        assert value not in serialized


def test_dlp_detects_and_redacts_enterprise_sensitive_fields():
    from app.services import dlp

    findings = dlp.detect_sensitive_data(CANARY_CLAUSE)
    redacted = dlp.redact_text(CANARY_CLAUSE)

    assert {
        "person_name",
        "china_id",
        "bank_card",
        "unified_social_credit_code",
        "mobile_phone",
        "email",
        "amount",
        "account",
        "company_name",
        "address",
    }.issubset({item.kind for item in findings})
    for placeholder in (
        "[姓名]",
        "[身份证号]",
        "[银行卡]",
        "[统一社会信用代码]",
        "[手机号]",
        "[邮箱]",
        "[金额]",
        "[账号]",
        "[企业名称]",
        "[地址]",
    ):
        assert placeholder in redacted
    _assert_no_canary(redacted)


def test_conservative_entity_rules_preserve_ordinary_legal_language():
    from app.services import dlp

    text = (
        "甲方与乙方同意完善公司治理制度。联系人应及时通知地址变更，"
        "法定代表人有权签署文件，任何一方不得泄露商业秘密。"
    )

    assert dlp.redact_text(text) == text
    assert dlp.detect_sensitive_data(text) == []


def test_feedback_writes_only_redacted_candidate_sample_and_audit(monkeypatch, caplog):
    import app.api as api

    store = DlpStore(_feedback_report())
    monkeypatch.setattr(deps, "_store_override", store)
    monkeypatch.setattr(settings, "app_api_key", "")
    monkeypatch.setattr(settings, "app_environment", "development")
    client = TestClient(api.app)

    candidate_response = client.post(
        "/feedback/rule-improvements/R-DLP-CANARY/rule-candidate"
    )
    sample_response = client.post(
        "/feedback/rule-improvements/R-DLP-CANARY/real-sample"
    )
    audit(
        "dlp.canary",
        "test",
        "canary",
        {"raw_clause": CANARY_CLAUSE, "nested": {"email": CANARY_VALUES[5]}},
        store=store,
        actor=ActorContext(
            actor_id=CANARY_VALUES[5],
            credential_id=CANARY_VALUES[4],
            tenant_id="default",
            roles=frozenset({"system_admin"}),
            scopes=frozenset({"*"}),
            auth_method="test",
        ),
    )

    assert candidate_response.status_code == 200
    assert sample_response.status_code == 200
    candidate = candidate_response.json()
    assert candidate["examples"]
    assert candidate["example_fingerprints"]
    assert candidate["source_refs"] == [
        "report:rpt-dlp-canary/finding:f-dlp-0/clause:c-001",
        "report:rpt-dlp-canary/finding:f-dlp-1/clause:c-001",
        "report:rpt-dlp-canary/finding:f-dlp-2/clause:c-001",
    ]
    assert "[手机号]" in candidate["examples"][0]
    sample = sample_response.json()
    assert "[手机号]" in sample["redacted_text"]
    assert sample["example_fingerprints"] == candidate["example_fingerprints"]
    assert sample["source_refs"] == candidate["source_refs"]
    assert sample["provenance_schema"] == "real-sample-provenance/v1"
    assert sample["provenance_version"] == 1
    _assert_no_canary(candidate)
    _assert_no_canary(sample_response.json())
    _assert_no_canary(store.candidates)
    _assert_no_canary(store.samples)
    _assert_no_canary([entry.model_dump(mode="json") for entry in store.logs])
    _assert_no_canary(caplog.text)


def test_manual_real_sample_provenance_is_generated_server_side(monkeypatch):
    import app.api as api
    from app.services import dlp

    store = DlpStore(_feedback_report())
    monkeypatch.setattr(deps, "_store_override", store)
    monkeypatch.setattr(settings, "app_api_key", "")
    monkeypatch.setattr(settings, "app_environment", "development")
    client = TestClient(api.app)
    forged = client.post(
        "/evaluation/real-samples",
        json={
            "name": "独立验证样本",
            "text": "甲方应在收到发票后90日内付款。",
            "expected_rule_ids": ["R-PATTERN-PAYMENT-CYCLE"],
            "must_not_hit": [],
            "source_label": "manual-independent",
            "example_fingerprints": ["0" * 64],
            "source_refs": ["caller-controlled"],
        },
    )
    assert forged.status_code == 422
    response = client.post(
        "/evaluation/real-samples",
        json={
            "name": "独立验证样本",
            "text": "甲方应在收到发票后90日内付款。",
            "expected_rule_ids": ["R-PATTERN-PAYMENT-CYCLE"],
            "must_not_hit": [],
            "source_label": "manual-independent",
        },
    )

    assert response.status_code == 200, response.text
    sample = response.json()
    assert sample["example_fingerprints"] == [
        dlp.fingerprint_text(sample["redacted_text"])
    ]
    assert sample["source_refs"] == []


def test_redacted_candidate_builds_safe_executable_rule_pattern():
    from app.services import dlp
    from app.services.iterations import _apply_candidate_to_engine

    protected = dlp.protect_examples([CANARY_CLAUSE])
    candidate = RuleCandidateItem(
        candidate_id="cand-dlp-safe-version",
        rule_id="R-DLP-CANARY",
        title="付款周期",
        action="promote",
        priority="high",
        recommendation="沉淀稳定命中",
        examples=protected.examples,
        example_fingerprints=protected.fingerprints,
        created_at="2026-07-10T00:00:00+00:00",
    )

    class Engine:
        def __init__(self):
            self.rule = {
                "id": "R-DLP-CANARY",
                "type": "pattern",
                "risk_level": "medium",
                "any_of": [],
                "suggestion": "复核付款周期",
            }
            attach_aggregate_views(self)

        def list_rules(self):
            return [dict(self.rule)]

        def update_rule(self, rule_id, updates):
            assert rule_id == self.rule["id"]
            self.rule.update(updates)
            return dict(self.rule)

    updated = _apply_candidate_to_engine(candidate, Engine())
    assert updated is not None
    _assert_no_canary(updated)
    pattern = updated["any_of"][0]
    assert re.search(pattern, CANARY_CLAUSE)
    assert re.search(pattern, protected.examples[0])


def test_autonomous_candidate_is_redacted_before_store_write(monkeypatch):
    from types import SimpleNamespace

    from app.services import iterations

    store = DlpStore()
    store.runs = []
    store.views.iterations.list_iteration_runs = lambda limit=50: list(store.runs[:limit])
    monkeypatch.setattr(
        iterations.feedback_service,
        "rule_improvements",
        lambda store: [
            SimpleNamespace(
                rule_id="R-DLP-CANARY",
                title="付款周期",
                priority="high",
                action="promote",
                recommendation="沉淀稳定命中",
            )
        ],
    )
    monkeypatch.setattr(
        iterations.feedback_service,
        "feedback_examples_for_rule",
        lambda rule_id, action, store: [CANARY_CLAUSE],
    )

    def fake_start(candidate_id, *, mode, policy, proposer_actor, agent, store):
        run = {
            "iteration_id": "iter-dlp-canary",
            "candidate_id": candidate_id,
            "mode": mode,
            "status": "evaluated",
        }
        store.runs.append(run)
        return run

    monkeypatch.setattr(iterations, "start_iteration", fake_start)

    result = iterations.run_autonomous_cycle(
        mode="shadow",
        max_candidates=1,
        policy=None,
        proposer_actor="automation-bot",
        agent=object(),
        store=store,
    )

    assert result["created"] == 1
    assert store.candidates[0]["example_fingerprints"]
    assert "[身份证号]" in store.candidates[0]["examples"][0]
    _assert_no_canary(store.candidates)
    _assert_no_canary(result)
