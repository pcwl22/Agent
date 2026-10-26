import copy
import json

import pytest

from app.verification.adjudication import (
    AdjudicationConfig,
    adjudication_profile,
    execute_adjudicated,
)
from app.verification.adjudication_runner import compare_adjudication
from app.verification.agent import AgentConfig, execute_agent
from app.verification.baseline import Budget, RunConfig
from app.verification.compact_adjudication import Assessment, controller_changes
from app.verification.models import VerificationDecision
from app.verification.provider import Completion, ProviderError
from eval.contract_nli.analyze_adjudication import analyze_paired, validate_branch
from eval.contract_nli.prepare import write_split


def read(*ids):
    return {"kind": "tool", "request": {"operation": "read_spans", "span_ids": ids}}


def proposal(outcome="Entailment", ids=(0, 1)):
    answer = {"outcome": outcome, "reason": "Source supports this whole candidate."}
    if outcome != "needs_review":
        answer[
            "checked_span_ids" if outcome == "NotMentioned" else "evidence_span_ids"
        ] = ids
    return {"kind": "assessment", "proposal": answer}


def judge(choice="adopt"):
    return {
        "kind": "adjudication",
        "choice": choice,
        "reason": "Checked both against source.",
    }


class Provider:
    def __init__(self, *actions):
        self.actions = list(actions)
        self.prompts = []

    def complete(self, messages, **kwargs):
        self.prompts.append(copy.deepcopy(messages))
        action = self.actions.pop(0)
        if isinstance(action, Exception):
            raise action
        return Completion(
            json.dumps(action),
            "fake",
            "id",
            "stop",
            {"prompt_tokens": 10, "completion_tokens": 5},
        )


def seed(dataset):
    config = RunConfig()
    return execute_agent(
        dataset.inputs[0],
        Provider(
            read(0),
            {
                "kind": "decision",
                "label": "Entailment",
                "evidence_span_ids": [0],
                "reason": "Initial source.",
            },
        ),
        config,
        Budget(config),
        settings=AgentConfig(),
        policy="v4",
    )


def branch(dataset, provider, mode="reviewer", config=None):
    config = config or RunConfig()
    initial = seed(dataset)
    snapshot = copy.deepcopy(initial)
    event = execute_adjudicated(
        dataset.inputs[0],
        provider,
        config,
        Budget(config),
        settings=AdjudicationConfig(),
        mode=mode,
        initial=initial,
        version="v3",
    )
    assert initial == snapshot
    validate_branch(dataset.inputs[0], event, initial, AgentConfig().tools, "v3")
    return event


@pytest.mark.parametrize("mode", ["self", "reviewer"])
@pytest.mark.parametrize("choice", ["keep", "adopt", "review"])
def test_selects_whole_candidate_and_audits_changes(dataset, mode, choice):
    provider = Provider(read(1), proposal(), judge(choice))
    event = branch(dataset, provider, mode)
    assert event["adjudication_completed"] and event["model_calls"] == 3
    assert event["reused_initial_model_calls"] == 2
    expected = {"keep": [0], "adopt": [0, 1], "review": []}[choice]
    assert event["decision"]["evidence_span_ids"] == expected
    assert event["decision"]["status"] == (
        "needs_review" if choice == "review" else "completed"
    )
    if choice == "keep":
        assert event["decision"] == event["initial_decision"]
    if choice == "adopt":
        assert event["decision"] == event["stages"][0]["event"]["decision"]
    context = next(
        json.loads(m["content"])["handoff"]["context"]
        for m in provider.prompts[-1]
        if m["role"] == "user"
        and "context" in json.loads(m["content"]).get("handoff", {})
    )
    assert context["controller_changes"]["added_span_ids"] == [1]
    assert context["controller_changes"]["removed_span_ids"] == []
    assert any(m["role"] == "assistant" for m in provider.prompts[-1]) == (
        mode == "self"
    )


def test_absence_checked_source_is_audited_but_not_final_positive_evidence(dataset):
    event = branch(dataset, Provider(read(1), proposal("NotMentioned"), judge()))
    assert event["decision"]["label"] == "NotMentioned"
    assert event["decision"]["evidence_span_ids"] == []
    report = Assessment.model_validate(event["stages"][0]["event"]["protocol_output"])
    assert report.proposal.checked_span_ids == (0, 1)
    delta = controller_changes(
        VerificationDecision.model_validate(event["initial_decision"]), report
    )
    assert (
        delta["removed_span_ids"] == [0] and delta["label"]["after"] == "NotMentioned"
    )


@pytest.mark.parametrize("choice", ["keep", "adopt", "review"])
def test_uncertain_proposal_cannot_become_completed_by_adoption(dataset, choice):
    event = branch(dataset, Provider(proposal("needs_review"), judge(choice)))
    assert event["decision"]["status"] == (
        "completed" if choice == "keep" else "needs_review"
    )


@pytest.mark.parametrize(
    "report",
    [
        proposal(ids=(1,)),
        proposal("NotMentioned", (1,)),
        proposal(ids=(999,)),
        proposal(ids=(0, 0)),
        proposal("NotMentioned", (0, 0)),
        proposal(ids=(True,)),
        proposal(ids=()),
        proposal("NotMentioned", ()),
        {
            "kind": "assessment",
            "proposal": {
                "outcome": "NotMentioned",
                "evidence_span_ids": [0],
                "reason": "Invalid variant.",
            },
        },
    ],
)
def test_invalid_proposal_stops_without_fallback_or_repair(dataset, report):
    event = branch(dataset, Provider(report))
    assert event["decision"]["status"] == "failed" and event["model_calls"] == 1
    assert not event["adjudication_completed"] and len(event["stages"]) == 1


@pytest.mark.parametrize(
    "action",
    [
        {**judge(), "evidence_span_ids": [1]},
        {**judge(), "choice": "revise"},
        read(1),
        ProviderError("HTTP_429", retryable=True),
    ],
)
def test_judge_cannot_rewrite_fetch_or_hide_failure(dataset, action):
    event = branch(
        dataset,
        Provider(proposal(ids=(0,)), action),
        config=RunConfig(max_rate_limit_events=1),
    )
    assert event["decision"]["status"] != "completed"
    assert not event["adjudication_completed"] and event["model_calls"] == 2
    assert len(event["tool_calls"]) == 1


def test_no_budget_for_judge_does_not_publish_proposal(dataset):
    event = branch(dataset, Provider(proposal(ids=(0,))), config=RunConfig(max_calls=1))
    assert not event["adjudication_completed"]
    assert event["decision"]["reason"] == "RUN_BUDGET_EXCEEDED"


def test_four_arms_share_initial_with_independent_protocol_audit(dataset, tmp_path):
    write_split(tmp_path, "data", dataset)
    initial_answer = {
        "kind": "decision",
        "label": "Entailment",
        "evidence_span_ids": [0],
        "reason": "Initial source.",
    }
    strict_assessment = {
        "kind": "assessment",
        "findings": [],
        "proposal": initial_answer,
    }
    strict_judge = {
        "kind": "adjudication",
        "resolution": "keep",
        "finding_verdicts": [],
        "answer": initial_answer,
    }
    provider = Provider(
        read(0),
        initial_answer,
        strict_assessment,
        strict_judge,
        strict_assessment,
        strict_judge,
        proposal(ids=(0,)),
        judge(),
        read(1),
        proposal(),
        judge(),
    )
    compare_adjudication(
        tmp_path / "data/inputs.jsonl",
        tmp_path / "run",
        provider=provider,
        public_provider={"model": "fake"},
        config=RunConfig(concurrency=1),
        settings=AdjudicationConfig(),
        cases=1,
        versions=("v2", "v3"),
    )
    report = analyze_paired(tmp_path / "data", tmp_path / "run", tmp_path / "analysis")
    assert report["actual_model_calls"] == 11
    branches = [r for mode, r in report["results"].items() if mode != "initial"]
    assert len({r["transitions"][0]["initial_event_sha256"] for r in branches}) == 1
    assert report["results"]["v3-reviewer"]["transitions"][0]["controller_changes"][
        "added_span_ids"
    ] == [1]
    assert len(provider.prompts) == 11


def test_strict_v2_profile_matches_frozen_historical_protocol():
    from pathlib import Path

    snapshot = Path(
        "artifacts/verification/p4-adjudication-v2-paired3-20261005/protocol.json"
    )
    if not snapshot.exists():
        pytest.skip("local historical experiment is optional")
    profiles = json.loads(snapshot.read_text(encoding="utf-8"))["profiles"]
    for mode in ("self", "reviewer"):
        assert adjudication_profile(mode, AdjudicationConfig()) == profiles[mode]
