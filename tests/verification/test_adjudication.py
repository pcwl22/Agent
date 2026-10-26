import copy
import json

import pytest
from pydantic import ValidationError

from app.verification.adjudication import (
    Adjudication,
    AdjudicationConfig,
    Assessment,
    answer_decision,
    execute_adjudicated,
    finish_adjudication,
    finish_assessment,
)
from app.verification.adjudication_runner import compare_adjudication
from app.verification.agent import AgentConfig, execute_agent
from app.verification.baseline import Budget, RunConfig
from app.verification.provider import Completion, ProviderError
from app.verification.tools import DocumentTools
from eval.contract_nli.analyze_adjudication import analyze_paired, validate_branch
from eval.contract_nli.prepare import write_split
from eval.contract_nli.retrieval_audit import trace_coverage


def read(*ids):
    return {"kind": "tool", "request": {"operation": "read_spans", "span_ids": ids}}


def answer(ids=(0,), label="Entailment"):
    return {
        "kind": "decision",
        "label": label,
        "evidence_span_ids": ids,
        "reason": "Source.",
    }


def finding(ids=(1,), category="additional_evidence"):
    return {
        "finding_id": "F1",
        "category": category,
        "evidence_span_ids": ids,
        "explanation": "Missing necessary source.",
    }


def assessment(findings=None, proposal=None):
    return {
        "kind": "assessment",
        "findings": [finding()] if findings is None else findings,
        "proposal": proposal or answer((0, 1)),
    }


def adjudication(outcome="accept", resolution="revise", result=None):
    return {
        "kind": "adjudication",
        "resolution": resolution,
        "finding_verdicts": [
            {
                "finding_id": "F1",
                "outcome": outcome,
                "evidence_span_ids": [1],
                "reason": "Checked source.",
            }
        ],
        "answer": result or answer((0, 1)),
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


def initial(dataset):
    config = RunConfig()
    return execute_agent(
        dataset.inputs[0],
        Provider(read(0), answer()),
        config,
        Budget(config),
        settings=AgentConfig(),
        policy="v4",
    )


def branch(dataset, provider, mode="reviewer", config=None, settings=None, budget=None):
    config = config or RunConfig()
    seed = initial(dataset)
    before = copy.deepcopy(seed)
    result = execute_adjudicated(
        dataset.inputs[0],
        provider,
        config,
        budget or Budget(config),
        settings=settings or AdjudicationConfig(),
        mode=mode,
        initial=seed,
    )
    assert seed == before
    return result


@pytest.mark.parametrize("mode", ["self", "reviewer"])
def test_grounded_revision_traverses_assessment_and_adjudication(dataset, mode):
    provider = Provider(read(1), assessment(), adjudication())
    row = branch(dataset, provider, mode)
    assert row["adjudication_completed"]
    assert row["decision"]["evidence_span_ids"] == [0, 1]
    assert row["model_calls"] == 3 and row["reused_initial_model_calls"] == 2
    assert [s["role"] for s in row["stages"]] == ["assessment", "adjudication"]
    assert len(row["tool_events"]) == 2
    assert trace_coverage(dataset.inputs[0], row, row["strategy"])[:2] == (
        {0, 1},
        {0, 1},
    )
    judge_prompt = provider.prompts[-1]
    if mode == "reviewer":
        assert not any(m["role"] == "assistant" for m in judge_prompt)
    else:
        assert any(m["role"] == "assistant" for m in judge_prompt)
    payload = next(
        json.loads(m["content"])["handoff"]["context"]
        for m in judge_prompt
        if m["role"] == "user"
        and "context" in json.loads(m["content"]).get("handoff", {})
    )
    assert payload["initial_draft"]["evidence_span_ids"] == [0]


def test_reject_all_findings_keeps_initial_instead_of_latest_proposal(dataset):
    row = branch(
        dataset,
        Provider(read(1), assessment(), adjudication("reject", "keep", answer())),
    )
    assert row["decision"]["evidence_span_ids"] == [0]
    assert row["stages"][0]["event"]["decision"]["evidence_span_ids"] == [0, 1]


def test_no_findings_can_keep_original(dataset):
    judge = {
        "kind": "adjudication",
        "resolution": "keep",
        "finding_verdicts": [],
        "answer": answer(),
    }
    row = branch(dataset, Provider(assessment([], answer()), judge))
    assert row["decision"]["status"] == "completed"


@pytest.mark.parametrize("kind", ["unresolved", "coverage_gap"])
def test_uncertainty_forces_review(dataset, kind):
    review = {"kind": "review", "reason": "Unresolved coverage."}
    report = (
        assessment([finding((), "coverage_gap")], review)
        if kind == "coverage_gap"
        else assessment()
    )
    judge = adjudication(
        "accept" if kind == "coverage_gap" else "unresolved", "review", review
    )
    provider = Provider(read(1), report, judge)
    row = branch(dataset, provider)
    assert row["decision"]["status"] == "needs_review" and row["adjudication_completed"]


@pytest.mark.parametrize(
    "tamper",
    [
        "missing",
        "duplicate",
        "unknown",
        "unread",
        "unresolved_keep",
        "reject_revise",
        "keep_changed",
        "revise_same",
        "review_decision",
    ],
)
def test_invalid_judgment_is_not_repaired_or_replaced_with_draft(dataset, tamper):
    judge = adjudication()
    if tamper == "missing":
        judge["finding_verdicts"] = []
    elif tamper == "duplicate":
        judge["finding_verdicts"] *= 2
    elif tamper == "unknown":
        judge["finding_verdicts"][0]["finding_id"] = "F2"
    elif tamper == "unread":
        judge["finding_verdicts"][0]["evidence_span_ids"] = [999]
    elif tamper == "unresolved_keep":
        judge = adjudication("unresolved", "keep", answer())
    elif tamper == "reject_revise":
        judge = adjudication("reject")
    elif tamper == "keep_changed":
        judge["resolution"] = "keep"
    elif tamper == "revise_same":
        judge["answer"] = answer()
    else:
        judge["resolution"] = "review"
    row = branch(dataset, Provider(read(1), assessment(), judge))
    assert row["decision"]["status"] == "failed"
    assert row["decision"]["reason"] == "INVALID_FINAL_DECISION"
    assert not row["adjudication_completed"] and row["model_calls"] == 3


@pytest.mark.parametrize(
    "report",
    [
        assessment([finding((999,))]),
        assessment([finding(), finding()]),
        assessment([], answer((0, 1))),
        assessment([finding((), "coverage_gap")], answer((0, 1))),
        assessment(
            [finding((1,))], answer((), "NotMentioned")
        ),  # removing 0 not grounded
    ],
)
def test_ungrounded_findings_or_changes_stop_before_judge(dataset, report):
    row = branch(dataset, Provider(read(1), report))
    assert row["decision"]["reason"] == "INVALID_FINAL_DECISION"
    assert len(row["stages"]) == 1


def test_schema_rejects_empty_substantive_findings_and_boolean_ids():
    with pytest.raises(ValidationError):
        Assessment.model_validate(assessment([finding(())]))
    with pytest.raises(ValidationError):
        Assessment.model_validate(assessment([finding((True,))]))
    schema = Assessment.model_json_schema()
    assert (
        schema["$defs"]["GroundedFinding"]["properties"]["evidence_span_ids"][
            "minItems"
        ]
        == 1
    )
    assert (
        "minItems"
        not in schema["$defs"]["CoverageGap"]["properties"]["evidence_span_ids"]
    )


def test_judge_cannot_fetch_extra_evidence(dataset):
    row = branch(dataset, Provider(read(1), assessment(), read(1)))
    assert row["decision"]["reason"] == "FINAL_ACTION_REQUIRED"
    assert len(row["tool_calls"]) == 2


def test_branch_abort_cannot_report_cached_initial_as_success(dataset):
    config = RunConfig()
    budget = Budget(config)
    budget.abort("HTTP_403")
    row = branch(dataset, Provider(), budget=budget, config=config)
    assert row["decision"]["status"] == "failed" and row["model_calls"] == 0


def test_global_exhaustion_before_judge_audits_assessment_prompt(dataset):
    row = branch(
        dataset, Provider(read(1), assessment()), config=RunConfig(max_calls=2)
    )
    assert row["decision"]["reason"] == "RUN_BUDGET_EXCEEDED"
    assert not row["adjudication_completed"]
    assert trace_coverage(dataset.inputs[0], row, row["strategy"])[:2] == (
        {0, 1},
        {0, 1},
    )


def test_paired_runner_generates_initial_once_and_stops_after_429(dataset, tmp_path):
    write_split(tmp_path, "data", dataset)
    provider = Provider(read(0), answer(), ProviderError("HTTP_429", retryable=True))
    result = compare_adjudication(
        tmp_path / "data/inputs.jsonl",
        tmp_path / "run",
        provider=provider,
        public_provider={"model": "fake"},
        config=RunConfig(concurrency=1, max_rate_limit_events=1),
        settings=AdjudicationConfig(),
        cases=1,
    )
    assert [r["mode"] for r in result["runs"]] == ["initial", "self"]
    assert result["unrun_modes"] == ["reviewer"]
    assert len(provider.prompts) == 3


def test_validators_do_not_grant_visibility_from_finding_ids(dataset):
    task = dataset.inputs[0]
    session = DocumentTools(task)
    session.execute(read(0)["request"])
    draft = answer_decision(
        task, Assessment.model_validate(assessment([], answer())).proposal
    )
    with pytest.raises(ValueError):
        finish_assessment(
            Assessment.model_validate(assessment()), task, session, initial=draft
        )
    with pytest.raises(ValueError):
        finish_adjudication(
            Adjudication.model_validate(adjudication()),
            task,
            session,
            initial=draft,
            assessment=Assessment.model_validate(assessment()),
        )


def test_paired_analysis_proves_identical_initial_and_actual_usage(dataset, tmp_path):
    write_split(tmp_path, "data", dataset)
    keep = {
        "kind": "adjudication",
        "resolution": "keep",
        "finding_verdicts": [],
        "answer": answer(),
    }
    provider = Provider(
        read(0),
        answer(),
        assessment([], answer()),
        keep,
        read(1),
        assessment(),
        adjudication(),
    )
    experiment = tmp_path / "run"
    compare_adjudication(
        tmp_path / "data/inputs.jsonl",
        experiment,
        provider=provider,
        public_provider={"model": "fake"},
        config=RunConfig(concurrency=1),
        settings=AdjudicationConfig(),
        cases=1,
    )
    report = analyze_paired(tmp_path / "data", experiment, tmp_path / "analysis")
    assert report["actual_model_calls"] == 7
    assert report["results"]["self"]["attributed_calls_including_initial"] == 4
    assert report["results"]["reviewer"]["attributed_calls_including_initial"] == 5
    assert (
        report["results"]["self"]["transitions"][0]["initial_event_sha256"]
        == report["results"]["reviewer"]["transitions"][0]["initial_event_sha256"]
    )


@pytest.mark.parametrize(
    "tamper", ["initial", "calls", "output", "ledger", "completion"]
)
def test_paired_stage_audit_detects_tampering(dataset, tamper):
    config = RunConfig()
    seed = initial(dataset)
    row = execute_adjudicated(
        dataset.inputs[0],
        Provider(read(1), assessment(), adjudication()),
        config,
        Budget(config),
        settings=AdjudicationConfig(),
        mode="reviewer",
        initial=seed,
    )
    row = json.loads(json.dumps(row))
    if tamper == "initial":
        row["initial_event_sha256"] = "0" * 64
    elif tamper == "calls":
        row["model_calls"] += seed["model_calls"]
    elif tamper == "output":
        row["stages"][-1]["event"]["protocol_output"]["resolution"] = "keep"
    elif tamper == "ledger":
        row["tool_events"] = []
    else:
        row["adjudication_completed"] = False
    with pytest.raises(ValueError):
        validate_branch(
            dataset.inputs[0], row, seed, AdjudicationConfig().initial.tools
        )
