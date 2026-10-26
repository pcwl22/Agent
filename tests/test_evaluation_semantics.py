"""Evaluation pass/fail semantic regression tests."""
from __future__ import annotations

from app.ports.views import attach_aggregate_views

import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app import evaluation
from app.auth import ActorContext
from app.evaluation import build_summary_from_cases
from app.models import Evidence, Finding, FindingType, RiskLevel, SourceType
from app.postgres_store import AuditWriteError
from app.routers.evaluation_runs import reset_evaluation_runs
from app.routers.feedback import accept_rule_candidate


class _UnexpectedRuleEngine:
    def __init__(self) -> None:
        self.perspectives: list[str] = []

    def test_text(self, _text: str, *, contract_type: str, review_perspective="neutral"):
        self.perspectives.append(
            getattr(review_perspective, "value", str(review_perspective))
        )
        return [
            Finding(
                id="f-001",
                finding_type=FindingType.RISKY_CLAUSE,
                risk_level=RiskLevel.LOW,
                title="额外命中",
                detail="测试。",
                suggestion="测试。",
                evidence=Evidence(source_type=SourceType.RULE, rule_id="R-UNEXPECTED"),
            )
        ]


def test_unexpected_rule_hit_fails_evaluation_case():
    engine = _UnexpectedRuleEngine()
    summary = build_summary_from_cases(
        [
            {
                "sample_id": "unexpected-hit",
                "redacted_text": "测试文本",
                "expected_rule_ids": [],
                "must_not_hit": [],
            }
        ],
        agent=SimpleNamespace(rule_engine=engine),
    )

    assert summary.passed == 0
    assert summary.failed == 1
    assert summary.unexpected == 1
    assert summary.results[0].unexpected == ["R-UNEXPECTED"]
    assert engine.perspectives == ["neutral"]


def test_evaluation_passes_each_real_sample_review_perspective_to_rule_engine():
    engine = _UnexpectedRuleEngine()

    build_summary_from_cases(
        [
            {
                "sample_id": "party-a",
                "redacted_text": "甲方样本",
                "review_perspective": "party_a",
                "expected_rule_ids": [],
                "must_not_hit": ["R-UNEXPECTED"],
            },
            {
                "sample_id": "party-b",
                "redacted_text": "乙方样本",
                "review_perspective": "party_b",
                "expected_rule_ids": [],
                "must_not_hit": ["R-UNEXPECTED"],
            },
        ],
        agent=SimpleNamespace(rule_engine=engine),
    )

    assert engine.perspectives == ["party_a", "party_b"]


def test_mutate_real_samples_serializes_concurrent_updates(monkeypatch, tmp_path: Path):
    samples_path = tmp_path / "real_samples.json"
    samples_path.write_text("[]", encoding="utf-8")
    monkeypatch.setattr(evaluation, "real_samples_path", lambda: samples_path)

    def append_sample(index: int) -> None:
        def mutate(samples: list[dict]) -> None:
            samples.append({"sample_id": f"sample-{index}"})

        evaluation.mutate_real_samples(mutate)

    with ThreadPoolExecutor(max_workers=8) as executor:
        list(executor.map(append_sample, range(40)))

    stored = evaluation.load_real_samples()
    assert len(stored) == 40
    assert {item["sample_id"] for item in stored} == {f"sample-{index}" for index in range(40)}


def test_rule_candidate_transition_is_compare_and_set(monkeypatch, tmp_path: Path):
    candidates_path = tmp_path / "rule_candidates.json"
    candidates_path.write_text(
        json.dumps([{"candidate_id": "cand-1", "status": "open"}]),
        encoding="utf-8",
    )
    monkeypatch.setattr(evaluation, "rule_candidates_path", lambda: candidates_path)

    def decide(status: str) -> str:
        try:
            evaluation.transition_rule_candidate(
                "cand-1",
                expected_status="open",
                new_status=status,
            )
        except evaluation.EvaluationStateConflict:
            return "conflict"
        return status

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(decide, ["accepted", "rejected"]))

    assert results.count("conflict") == 1
    assert evaluation.load_rule_candidates()[0]["status"] in {"accepted", "rejected"}


class _AuditStore:
    def __init__(self) -> None:
        self.logs: list[tuple[str, str, str, dict]] = []
        attach_aggregate_views(self)

    def add_audit(self, action: str, resource_type: str, resource_id: str, detail: dict) -> None:
        self.logs.append((action, resource_type, resource_id, detail))


def test_reset_evaluation_runs_writes_audit_log(monkeypatch, tmp_path: Path):
    runs_path = tmp_path / "evaluation_runs.json"
    runs_path.write_text('[{"cases": 1}]', encoding="utf-8")
    monkeypatch.setattr(evaluation, "evaluation_runs_path", lambda: runs_path)
    store = _AuditStore()

    result = reset_evaluation_runs(
        actor_context=ActorContext(
            actor_id="evaluator",
            roles=frozenset({"system_admin"}),
            scopes=frozenset({"evaluation:write"}),
            auth_method="test",
        ),
        store=store,
    )

    assert result == {"status": "reset"}
    assert json.loads(runs_path.read_text(encoding="utf-8")) == []
    assert store.logs[0][0:3] == (
        "evaluation.run.reset",
        "evaluation_run",
        "all",
    )
    assert store.logs[0][3]["actor_id"] == "evaluator"
    assert store.logs[0][3]["credential_id"] == "test:evaluator"


def test_reset_evaluation_runs_returns_503_when_atomic_audit_fails():
    class AtomicFailureStore:
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            attach_aggregate_views(self)
        def reset_evaluation_runs_with_audit(self, _audit: dict) -> None:
            raise AuditWriteError("injected audit failure")

    with pytest.raises(HTTPException) as exc_info:
        reset_evaluation_runs(
            actor_context=ActorContext(
                actor_id="evaluator",
                roles=frozenset({"system_admin"}),
                scopes=frozenset({"evaluation:write"}),
                auth_method="test",
            ),
            store=AtomicFailureStore(),
        )

    assert exc_info.value.status_code == 503


class _WriteTrackingRuleEngine:
    def __init__(self, *, fail_save: bool = False) -> None:
        self.updated = False
        self.fail_save = fail_save
        self.rule = {
            "id": "R-TEST",
            "name": "测试规则",
            "type": "pattern",
            "finding_type": "risky_clause",
            "risk_level": "medium",
            "enabled": True,
            "reference": "测试",
            "suggestion": "原始建议",
            "keywords": [],
            "any_of": ["测试"],
            "none_of": [],
            "capture_hint": "",
            "value_kind": "",
            "unit_label": "",
            "threshold": None,
            "compare": "",
            "contract_types": [],
            "exclude_contract_types": [],
            "applicable_contract_types": [],
            "language": "zh",
            "display_id": "R-TEST",
        }
        attach_aggregate_views(self)

    def list_rules(self) -> list[dict]:
        return [dict(self.rule)]

    def update_rule(self, _rule_id: str, updates: dict) -> dict:
        self.updated = True
        self.rule.update(updates)
        return dict(self.rule)

    def save_version(self, _message: str) -> dict:
        if self.fail_save:
            raise RuntimeError("save failed")
        return {"version_id": "v-test"}


def _candidate_payload() -> list[dict]:
    return [
        {
            "candidate_id": "cand-1",
            "rule_id": "R-TEST",
            "title": "测试候选",
            "action": "promote",
            "priority": "medium",
            "recommendation": "补充命中样本",
            "examples": ["新增模式"],
            "status": "open",
            "created_at": "2026-07-10T00:00:00+00:00",
        }
    ]


def test_legacy_accept_candidate_fails_closed_before_any_write(monkeypatch, tmp_path: Path):
    candidates_path = tmp_path / "rule_candidates.json"
    candidates_path.write_text(json.dumps(_candidate_payload()), encoding="utf-8")
    monkeypatch.setattr(evaluation, "rule_candidates_path", lambda: candidates_path)
    monkeypatch.setattr(
        evaluation,
        "_write_json",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("legacy accept attempted a write")),
    )
    engine = _WriteTrackingRuleEngine()
    store = _AuditStore()

    with pytest.raises(HTTPException) as exc_info:
        accept_rule_candidate("cand-1")

    assert exc_info.value.status_code == 409
    assert "POST /iterations" in str(exc_info.value.detail)
    assert engine.updated is False
    assert evaluation.load_rule_candidates()[0]["status"] == "open"
    assert store.logs == []


def test_legacy_accept_candidate_never_calls_rule_version_save(monkeypatch, tmp_path: Path):
    candidates_path = tmp_path / "rule_candidates.json"
    candidates_path.write_text(json.dumps(_candidate_payload()), encoding="utf-8")
    monkeypatch.setattr(evaluation, "rule_candidates_path", lambda: candidates_path)
    engine = _WriteTrackingRuleEngine(fail_save=True)

    with pytest.raises(HTTPException) as exc_info:
        accept_rule_candidate("cand-1")

    assert exc_info.value.status_code == 409
    assert evaluation.load_rule_candidates()[0]["status"] == "open"
    assert engine.rule["suggestion"] == "原始建议"
    assert engine.rule["any_of"] == ["测试"]


def test_synthetic_evaluation_cases_match_offline_runner_rule_ids():
    from eval.run_eval import _synthetic_eval_cases

    online = [case["expected_rule_ids"] for case in evaluation.synthetic_eval_cases()]
    offline = [case["expected_rule_ids"] for case in _synthetic_eval_cases()]

    assert online == offline
