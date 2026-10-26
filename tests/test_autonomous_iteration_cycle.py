"""TDD contract for feedback-driven autonomous iteration cycles."""
from __future__ import annotations

from app.ports.views import attach_aggregate_views

from types import SimpleNamespace

import pytest


class CycleStore:
    def __init__(self) -> None:
        self.candidates: list[dict] = []
        self.runs: list[dict] = []
        attach_aggregate_views(self)

    def list_rule_candidates(self, status: str = "all") -> list[dict]:
        if status == "all":
            return list(self.candidates)
        return [item for item in self.candidates if item.get("status") == status]

    def create_rule_candidate(self, candidate: dict) -> dict:
        self.candidates.append(dict(candidate))
        return dict(candidate)

    def list_iteration_runs(self, limit: int = 50) -> list[dict]:
        return list(self.runs[:limit])


def _improvement(**overrides):
    payload = {
        "rule_id": "R-PATTERN-PAYMENT-CYCLE",
        "title": "付款周期",
        "priority": "high",
        "action": "narrow",
        "recommendation": "收窄误报条件",
    }
    payload.update(overrides)
    return SimpleNamespace(**payload)


def test_autonomous_cycle_rejects_weak_policy_before_creating_candidates(monkeypatch):
    from app.services import iterations

    store = CycleStore()
    monkeypatch.setattr(
        iterations.feedback_service,
        "rule_improvements",
        lambda _store: [_improvement()],
    )
    monkeypatch.setattr(
        iterations.feedback_service,
        "feedback_examples_for_rule",
        lambda *_args: ["脱敏测试证据"],
    )

    with pytest.raises(iterations.IterationError, match="不得弱化"):
        iterations.run_autonomous_cycle(
            mode="shadow",
            max_candidates=5,
            policy={"min_cases": 1},
            agent=object(),
            store=store,
        )

    assert store.candidates == []
    assert store.runs == []


def test_autonomous_cycle_creates_one_deduplicated_shadow_run(monkeypatch):
    from app.services import iterations

    store = CycleStore()
    monkeypatch.setattr(
        iterations.feedback_service,
        "rule_improvements",
        lambda store: [_improvement(), _improvement()],
    )
    monkeypatch.setattr(
        iterations.feedback_service,
        "feedback_examples_for_rule",
        lambda rule_id, action, store: ["乙方应在三日内付款。"],
    )

    def fake_start(candidate_id, *, mode, policy, proposer_actor, agent, store):
        run = {
            "iteration_id": "iter-created",
            "candidate_id": candidate_id,
            "mode": mode,
            "status": "evaluated",
            "proposer_actor": proposer_actor,
        }
        store.runs.append(run)
        return run

    monkeypatch.setattr(iterations, "start_iteration", fake_start)

    first = iterations.run_autonomous_cycle(
        mode="shadow", max_candidates=5, policy=None, proposer_actor="automation-bot", agent=object(), store=store
    )
    second = iterations.run_autonomous_cycle(
        mode="shadow", max_candidates=5, policy=None, proposer_actor="automation-bot", agent=object(), store=store
    )

    assert first["created"] == 1
    assert first["reused"] == 1
    assert first["iterations"][0]["mode"] == "shadow"
    assert second["created"] == 0
    assert second["reused"] == 2
    assert len(store.candidates) == 1
    assert len(store.runs) == 1
    assert store.candidates[0]["source"] == "autonomous"
    assert store.candidates[0]["created_by"] == "automation-bot"
    assert store.candidates[0]["fingerprint"]


def test_autonomous_cycle_reuses_latest_run_for_open_candidate(monkeypatch):
    from app.services import iterations

    store = CycleStore()
    store.candidates.append(
        {
            "candidate_id": "cand-existing",
            "fingerprint": "existing-fingerprint",
            "status": "open",
        }
    )
    store.runs.extend(
        [
            {
                "iteration_id": "iter-latest",
                "candidate_id": "cand-existing",
                "status": "evaluated",
            },
            {
                "iteration_id": "iter-older",
                "candidate_id": "cand-existing",
                "status": "failed",
            },
        ]
    )
    monkeypatch.setattr(
        iterations.feedback_service,
        "rule_improvements",
        lambda _store: [_improvement()],
    )
    monkeypatch.setattr(
        iterations.feedback_service,
        "feedback_examples_for_rule",
        lambda *_args: ["乙方应在三日内付款。"],
    )
    monkeypatch.setattr(
        iterations,
        "_candidate_fingerprint",
        lambda *_args: "existing-fingerprint",
    )

    result = iterations.run_autonomous_cycle(
        mode="shadow",
        max_candidates=5,
        policy=None,
        agent=object(),
        store=store,
    )

    assert result["iterations"] == [store.runs[0]]


def test_autonomous_cycle_does_not_reuse_terminal_candidate(monkeypatch):
    from app.services import iterations

    store = CycleStore()
    store.candidates.append(
        {
            "candidate_id": "cand-rejected",
            "fingerprint": "terminal-fingerprint",
            "status": "rejected",
        }
    )
    monkeypatch.setattr(
        iterations.feedback_service,
        "rule_improvements",
        lambda _store: [_improvement()],
    )
    monkeypatch.setattr(
        iterations.feedback_service,
        "feedback_examples_for_rule",
        lambda *_args: ["乙方应在三日内付款。"],
    )
    monkeypatch.setattr(
        iterations,
        "_candidate_fingerprint",
        lambda *_args: "terminal-fingerprint",
    )

    monkeypatch.setattr(
        iterations,
        "start_iteration",
        lambda *_args, **_kwargs: pytest.fail("terminal candidate must not start an iteration"),
    )

    result = iterations.run_autonomous_cycle(
        mode="shadow",
        max_candidates=5,
        policy=None,
        agent=object(),
        store=store,
    )

    assert result["created"] == 0
    assert result["reused"] == 0
    assert result["skipped"] == 1
    assert len(store.candidates) == 1


def test_autonomous_cycle_skips_non_high_priority_and_missing_evidence(monkeypatch):
    from app.services import iterations

    store = CycleStore()
    monkeypatch.setattr(
        iterations.feedback_service,
        "rule_improvements",
        lambda store: [
            _improvement(priority="medium"),
            _improvement(rule_id="R-REVIEW", action="review"),
            _improvement(rule_id="R-NO-EVIDENCE"),
        ],
    )
    monkeypatch.setattr(
        iterations.feedback_service,
        "feedback_examples_for_rule",
        lambda rule_id, action, store: [],
    )

    result = iterations.run_autonomous_cycle(
        mode="shadow", max_candidates=5, policy=None, proposer_actor="automation-bot", agent=object(), store=store
    )

    assert result["created"] == 0
    assert result["skipped"] == 3
    assert store.candidates == []


def test_auto_cycle_requires_explicit_feature_flag(monkeypatch):
    from app.services import iterations

    monkeypatch.setattr(iterations.settings, "iteration_auto_promote_enabled", False)

    with pytest.raises(iterations.IterationError, match="未启用"):
        iterations.run_autonomous_cycle(
            mode="auto",
            max_candidates=1,
            policy=None,
            proposer_actor="automation-bot",
            agent=object(),
            store=CycleStore(),
        )
