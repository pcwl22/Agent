from __future__ import annotations

import re
import json
from types import SimpleNamespace

import pytest

from app.agent import ContractReviewAgent
from app.config import Settings
from app.llm_reviewer import LLMReviewer
from app.models import (
    Clause,
    Evidence,
    Finding,
    FindingType,
    LLMReviewOutput,
    ReviewReport,
    RiskLevel,
    RiskSummary,
    SourceType,
)
from app.services.exceptions import ConflictError
from app.storage import InMemoryStore
from app.rule_engine import RuleEngine


def _finding(
    title: str,
    *,
    risk: RiskLevel = RiskLevel.MEDIUM,
    source: SourceType = SourceType.RULE,
    finding_type: FindingType = FindingType.RISKY_CLAUSE,
    rule_id: str | None = "R-TEST",
) -> Finding:
    return Finding(
        id=f"raw-{title}",
        finding_type=finding_type,
        risk_level=risk,
        title=title,
        detail=f"{title} detail",
        suggestion=f"{title} suggestion",
        clause_id="c-001",
        evidence=Evidence(
            source_type=source,
            rule_id=rule_id if source == SourceType.RULE else None,
            quote=title if source == SourceType.LLM else None,
        ),
    )


def _agent_without_llm() -> ContractReviewAgent:
    agent = ContractReviewAgent()
    agent.llm_reviewer.review_clauses = lambda clauses, review_perspective: (
        [],
        {
            "enabled": False,
            "reviewed": 0,
            "degraded": False,
            "degraded_clauses": 0,
            "invalid_evidence_quotes": 0,
        },
    )
    return agent


def test_new_report_id_uses_full_uuid_entropy():
    report = _agent_without_llm().review("第一条 付款。".encode(), "contract.txt")

    assert re.fullmatch(r"rpt-[0-9a-f]{32}", report.report_id)


def test_new_report_insert_conflict_never_overwrites_existing_report():
    store = InMemoryStore()
    original = ReviewReport(
        report_id="rpt-duplicate",
        contract_name="original.txt",
        full_text="original",
        summary=RiskSummary(),
    )
    replacement = original.model_copy(update={"contract_name": "replacement.txt"})
    store.views.reports.save_report(original)

    with pytest.raises(ConflictError):
        store.views.reports.save_report(replacement)

    assert store.views.reports.get_report(original.report_id).contract_name == "original.txt"


def test_review_uses_one_immutable_rule_identity_even_if_live_engine_changes():
    agent = _agent_without_llm()
    snapshot = SimpleNamespace(
        version="rules-v1",
        revision=7,
        artifact_identity={
            "manifest_sha256": "a" * 64,
            "status": "verified",
            "key_id": "key-1",
        },
    )
    agent.rule_engine.capture_execution_snapshot = lambda: snapshot

    def run_snapshot(captured, *_args, **_kwargs):
        assert captured is snapshot
        agent.rule_engine.version = "rules-v2"
        return [_finding("旧快照规则发现")]

    agent.rule_engine.run_snapshot = run_snapshot

    report = agent.review("第一条 付款。".encode(), "contract.txt")

    assert report.findings[0].title == "旧快照规则发现"
    assert report.rule_version == "rules-v1"
    assert report.rule_revision == 7
    assert report.rule_artifact_sha256 == "a" * 64
    assert report.rule_artifact_status == "verified"
    assert report.rule_artifact_key_id == "key-1"


def test_rule_engine_snapshot_remains_executable_and_rejects_revision_regression(tmp_path):
    rules = tmp_path / "rules.yaml"
    rules.write_text(
        """
version: v1
contract_type: general_commercial
rules:
  - id: R-V1
    type: presence
    name: v1 required
    finding_type: missing_clause
    risk_level: high
    keywords: [v1-present]
""".strip(),
        encoding="utf-8",
    )
    engine = RuleEngine(rules)
    v1 = engine.snapshot()
    assert engine.apply_snapshot(
        v1,
        revision=7,
        artifact_identity={"manifest_sha256": "a" * 64},
    )
    captured = engine.capture_execution_snapshot()
    v2 = {
        **v1,
        "version": "v2",
        "rules": [{**v1["rules"][0], "id": "R-V2", "name": "v2 required"}],
    }
    assert engine.apply_snapshot(
        v2,
        revision=8,
        artifact_identity={"manifest_sha256": "b" * 64},
    )
    assert engine.apply_snapshot(v1, revision=7, artifact_identity={}) is False

    findings = engine.run_snapshot(captured, "正文", [Clause(id="c-1", index=1, text="正文")])

    assert {item.evidence.rule_id for item in findings} == {"R-V1"}
    live = engine.capture_execution_snapshot()
    assert live.version == "v2"
    assert live.revision == 8


def test_rule_engine_failure_is_machine_visible_in_report():
    agent = _agent_without_llm()
    snapshot = SimpleNamespace(version="rules-v1", revision=3, artifact_identity={})
    agent.rule_engine.capture_execution_snapshot = lambda: snapshot
    agent.rule_engine.run_snapshot = lambda *_args, **_kwargs: (_ for _ in ()).throw(
        RuntimeError("rule engine unavailable")
    )

    report = agent.review("第一条 付款。".encode(), "contract.txt")

    assert report.pipeline_status == "degraded"
    assert report.rule_engine_executed is False
    assert "rule_engine" in report.degraded_steps
    assert "RULE_ENGINE_FAILED" in report.error_codes
    trace = next(item for item in report.trace if item.step == "rule_engine")
    assert trace.status == "degraded"
    assert trace.error_code == "RULE_ENGINE_FAILED"


def test_aggregation_does_not_merge_findings_only_because_details_share_topics():
    rule = _finding("解除权不对等")
    llm = _finding("违约责任过重", source=SourceType.LLM)
    rule.detail = "解除条款同时提及违约责任。"
    llm.detail = "违约责任过重，但也提到解除。"

    merged = ContractReviewAgent._merge_findings([rule], [], [llm])

    assert len(merged) == 2


def test_llm_partial_failure_marks_report_degraded():
    agent = ContractReviewAgent()
    agent.llm_reviewer.review_clauses = lambda clauses, review_perspective: (
        [],
        {
            "enabled": True,
            "reviewed": len(clauses),
            "degraded": True,
            "degraded_clauses": 1,
            "invalid_evidence_quotes": 0,
        },
    )

    report = agent.review("第一条 付款。".encode(), "contract.txt")

    assert report.pipeline_status == "degraded"
    assert "llm_review" in report.degraded_steps
    assert "LLM_PARTIAL_FAILURE" in report.error_codes


def test_llm_stage_exception_keeps_hard_failure_code():
    agent = ContractReviewAgent()
    agent.llm_reviewer.review_clauses = lambda *_args, **_kwargs: (_ for _ in ()).throw(
        RuntimeError("provider unavailable")
    )

    report = agent.review("第一条 付款。".encode(), "contract.txt")

    assert "LLM_REVIEW_FAILED" in report.error_codes
    assert "LLM_PARTIAL_FAILURE" not in report.error_codes


def test_merge_failure_keeps_unique_ids_and_marks_report_degraded(monkeypatch):
    agent = _agent_without_llm()
    monkeypatch.setattr(
        agent,
        "_merge_findings",
        lambda *_args: (_ for _ in ()).throw(RuntimeError("merge failed")),
    )

    report = agent.review("第一条 付款。".encode(), "contract.txt")

    assert report.pipeline_status == "degraded"
    assert "MERGE_FAILED" in report.error_codes
    assert [item.id for item in report.findings] == [
        f"f-{index:03d}" for index in range(1, len(report.findings) + 1)
    ]
    assert all(item.metadata.get("rewrite_suggestion") for item in report.findings)


def test_empty_parse_result_returns_explicit_failed_report(monkeypatch):
    agent = _agent_without_llm()
    monkeypatch.setattr("app.agent.parser.extract_text_from_bytes", lambda *_args: "")

    report = agent.review(b"empty", "contract.txt")

    assert report.pipeline_status == "failed"
    assert report.rule_engine_executed is False
    assert report.error_codes == ["PARSE_EMPTY"]


def test_same_clause_and_finding_type_do_not_merge_unrelated_risks():
    payment = _finding("付款周期过长", risk=RiskLevel.MEDIUM)
    liability = _finding(
        "无限责任",
        risk=RiskLevel.HIGH,
        source=SourceType.LLM,
        rule_id=None,
    )

    merged = ContractReviewAgent._merge_findings([payment], [], [liability])

    assert len(merged) == 2
    assert {item.title for item in merged} == {"付款周期过长", "无限责任"}


def test_related_cross_source_aggregation_preserves_highest_risk():
    rule = _finding("知识产权归属不利", risk=RiskLevel.MEDIUM)
    llm = _finding(
        "知识产权保证责任过重",
        risk=RiskLevel.HIGH,
        source=SourceType.LLM,
        finding_type=FindingType.UNFAVORABLE,
        rule_id=None,
    )

    merged = ContractReviewAgent._merge_findings([rule], [], [llm])

    assert len(merged) == 1
    assert merged[0].risk_level == RiskLevel.HIGH
    assert merged[0].metadata["aggregated_findings"][0]["title"] == llm.title


def test_llm_quote_not_present_in_clause_is_removed_and_marked_invalid(monkeypatch):
    monkeypatch.setattr("app.llm_reviewer.settings.deepseek_api_key", "")
    clause = Clause(id="c-001", index=1, text="甲方应在30日内付款。")
    output = LLMReviewOutput.model_validate(
        {
            "findings": [
                {
                    "finding_type": "risky_clause",
                    "risk_level": "high",
                    "title": "无限责任",
                    "detail": "责任没有上限",
                    "suggestion": "增加责任上限",
                    "quote": "乙方承担无限责任",
                }
            ]
        }
    )

    finding = LLMReviewer()._assemble_findings(clause, output)[0]

    assert finding.evidence.quote is None
    assert finding.metadata["evidence_quote_valid"] is False
    assert finding.metadata["evidence_quote_status"] == "not_in_clause"
    assert "乙方承担无限责任" not in finding.model_dump_json()


def test_production_external_llm_is_denied_until_tenant_explicitly_allows_it():
    default = Settings(app_environment="production", deepseek_api_key="secret")
    allowed = Settings(
        app_environment="production",
        deepseek_api_key="secret",
        llm_tenant_policies_json=json.dumps({"tenant-a": "allow_raw"}),
    )

    assert default.llm_policy_for_tenant("tenant-a") == "deny"
    assert allowed.llm_policy_for_tenant("tenant-a") == "allow_raw"
    assert allowed.llm_policy_for_tenant("tenant-b") == "deny"


def test_llm_reviewer_deny_policy_never_enables_external_processing(monkeypatch):
    monkeypatch.setattr("app.llm_reviewer.settings.deepseek_api_key", "secret")
    reviewer = LLMReviewer(external_processing_policy="deny")

    findings, stats = reviewer.review_clauses(
        [Clause(id="c-001", index=1, text="付款条款")]
    )

    assert findings == []
    assert stats["enabled"] is False
    assert stats["external_processing_policy"] == "deny"


def test_llm_cache_is_lru_bounded(monkeypatch):
    monkeypatch.setattr("app.llm_reviewer.settings.deepseek_api_key", "secret")
    monkeypatch.setattr("app.llm_reviewer.settings.llm_cache_max_entries", 2)
    reviewer = LLMReviewer(external_processing_policy="allow_raw")
    output = LLMReviewOutput(findings=[])
    monkeypatch.setattr(reviewer, "_call_and_parse", lambda _messages: (output, None))
    clauses = [Clause(id=f"c-{index}", index=index, text=f"条款 {index}") for index in range(3)]

    for clause in clauses:
        reviewer.review_clause(clause)

    assert len(reviewer._cache) == 2
    assert reviewer._cache_key(clauses[0], "neutral") not in reviewer._cache


def test_penalty_rewrite_template_avoids_vague_time_self_conflict():
    from pathlib import Path
    from app.models import ReviewPerspective

    agent = _agent_without_llm()
    raw = (Path(__file__).resolve().parent.parent / "samples" / "payment_penalty_contract.txt").read_bytes()
    before = agent.review(raw, "payment_penalty_contract.txt", review_perspective=ReviewPerspective.PARTY_B)
    penalty = next(f for f in before.findings if f.evidence.rule_id == "R-PATTERN-PENALTY-RATE-TOTAL")
    rewrite = penalty.metadata.get("rewrite_suggestion", "")
    assert rewrite and "必要时" not in rewrite

    clause = next(c for c in before.clauses if c.id == penalty.clause_id)
    revised_text = before.full_text.replace(clause.text, rewrite, 1)
    after = agent.review(revised_text.encode("utf-8"), "payment_penalty_contract.txt", review_perspective=ReviewPerspective.PARTY_B)
    after_ids = {f.evidence.rule_id for f in after.findings}
    assert "R-PATTERN-PENALTY-RATE-TOTAL" not in after_ids
    assert "R-PATTERN-VAGUE-TIME" not in after_ids


def test_cross_source_aggregation_merges_unilateral_explanation_right_hit():
    rule = _finding("单方变更/解释权条款", risk=RiskLevel.HIGH, rule_id="R-PATTERN-UNILATERAL-CHANGE")
    llm = _finding(
        "约定甲方享有条款最终解释权",
        risk=RiskLevel.HIGH,
        source=SourceType.LLM,
        finding_type=FindingType.UNFAVORABLE,
        rule_id=None,
    )
    merged = ContractReviewAgent._merge_findings([rule], [], [llm])
    assert len(merged) == 1
    assert merged[0].metadata["aggregated_findings"][0]["title"] == llm.title


def test_clause_agent_skips_llm_classification_when_disabled(monkeypatch):
    from app.agents.clause_agent import ClauseAgent
    from app.models import Clause as ReviewClause

    monkeypatch.setattr("app.agents.clause_agent.settings.clause_llm_classify_enabled", False)
    called = []
    monkeypatch.setattr(
        "app.agents.clause_agent.classify_clauses_with_llm",
        lambda *_a, **_kw: called.append(True) or ([], 0, 0),
    )
    agent = _agent_without_llm()
    state = {
        "full_text": "第一条 付款\n甲方应在30日内付款。",
        "filename": "test.txt",
        "trace": [],
        "clauses": [ReviewClause(id="c-001", index=0, heading="第一条 付款", text="甲方应在30日内付款。")],
    }
    res = ClauseAgent(agent).run(state)
    assert called == []
    assert res["clause_categories"][0]["category"] == "付款"


def test_infer_contract_type_keeps_loan_with_guarantee_clauses_in_loan():
    from app.contract_taxonomy import infer_contract_type

    code, _ = infer_contract_type(
        "借款担保合同-样本6.txt",
        "关于供应链周转借款担保的确认书。担保合同范围包含抵押权与保证责任，定金与担保人承担担保责任。",
    )
    assert code == "loan"
