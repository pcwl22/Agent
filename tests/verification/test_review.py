import copy
import json
from functools import partial

import pytest
from pydantic import ValidationError

from app.verification.agent import (
    AgentConfig,
    AgentContinuation,
    execute_agent,
    execution_profile,
)
from app.verification.baseline import Budget, RunConfig, run
from app.verification.provider import Completion, ProviderError
from app.verification.review import ReviewConfig, execute_review, review_profile
from app.verification.review_runner import compare_reviews
from app.verification.tools import ToolLimits
from eval.contract_nli.analyze_run import analyze
from eval.contract_nli.prepare import write_split
from eval.contract_nli.retrieval_audit import audit, trace_coverage


def read(*ids):
    return {"kind": "tool", "request": {"operation": "read_spans", "span_ids": ids}}


def decision(ids=(0,), label="Entailment", reason="Source supports this."):
    return {
        "kind": "decision",
        "label": label,
        "evidence_span_ids": ids,
        "reason": reason,
    }


REVIEW = {"kind": "review", "reason": "Insufficient evidence."}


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
            {"prompt_tokens": 20, "completion_tokens": 10},
        )


def execute(dataset, provider, mode="reviewer", settings=None, config=None):
    config = config or RunConfig()
    return execute_review(
        dataset.inputs[0],
        provider,
        config,
        Budget(config),
        settings=settings or ReviewConfig(),
        mode=mode,
    )


@pytest.mark.parametrize("mode", ["reviewer", "self"])
def test_followup_adds_evidence_and_records_both_stages_without_double_counting(
    dataset, mode
):
    provider = Provider(read(0), decision(), read(1), decision((0, 1)))
    row = execute(dataset, provider, mode)
    assert row["decision"]["evidence_span_ids"] == [0, 1]
    assert row["initial_decision"]["evidence_span_ids"] == [0]
    assert row["model_calls"] == 4 and len(row["attempts"]) == 4
    assert len(row["tool_calls"]) == len(row["tool_events"]) == 2
    assert row["stages"][1]["event"]["inherited_tool_calls"] == 1
    assert row["revision"]["added_span_ids"] == [1]
    assert row["reserved_tokens"] == sum(
        s["event"]["reserved_tokens"] for s in row["stages"]
    )
    assert trace_coverage(dataset.inputs[0], row, row["strategy"]) == (
        {0, 1},
        {0, 1},
        30,
        2,
        0,
    )


def test_reviewer_gets_only_real_source_and_structured_draft_not_prior_actions(dataset):
    provider = Provider(read(0), decision(), REVIEW)
    execute(dataset, provider)
    follow = provider.prompts[2]
    assert all(m["role"] != "assistant" for m in follow)
    assert "evidence reviewer" in follow[0]["content"]
    source = [
        json.loads(m["content"])["tool_result"]
        for m in follow
        if m["role"] == "user" and "tool_result" in json.loads(m["content"])
    ]
    assert len(source) == 1 and source[0]["passages"][0]["span_id"] == 0
    assert dataset.inputs[0].text[16:] not in json.dumps(follow)
    handoff = next(
        json.loads(m["content"])["handoff"]
        for m in follow
        if m["role"] == "user" and "handoff" in json.loads(m["content"])
    )
    assert handoff["draft"]["label"] == "Entailment"
    assert "untrusted" in handoff["source_note"]


def test_self_review_keeps_transcript_and_reason_only_change_is_not_label_revision(
    dataset,
):
    provider = Provider(read(0), decision(), decision(reason="Checked again."))
    row = execute(dataset, provider, "self")
    assert (
        provider.prompts[2][: len(row["stages"][0]["event"]["transcript"])]
        == row["stages"][0]["event"]["transcript"]
    )
    assert row["revision"] == {
        "label_changed": False,
        "status_changed": False,
        "added_span_ids": [],
        "removed_span_ids": [],
    }


@pytest.mark.parametrize(
    "action,reason",
    [
        (decision((1,)), "EVIDENCE_NOT_OBSERVED"),
        ({**decision(), "status": "completed"}, "INVALID_AGENT_ACTION"),
        (ProviderError("HTTP_429", retryable=True), "RATE_LIMIT_CIRCUIT_OPEN"),
    ],
)
def test_followup_failure_never_silently_falls_back_to_valid_initial(
    dataset, action, reason
):
    row = execute(
        dataset,
        Provider(read(0), decision(), action),
        config=RunConfig(max_rate_limit_events=1),
    )
    assert row["initial_decision"]["status"] == "completed"
    assert row["decision"]["reason"] == reason
    assert row["decision"]["label"] is None


@pytest.mark.parametrize(
    "actions",
    [
        [decision()],  # unread source
        [{"kind": "unknown"}],
        [read(0), decision((1,))],  # unavailable evidence
    ],
)
def test_invalid_initial_cannot_be_semantically_retried_by_reviewer(dataset, actions):
    row = execute(dataset, Provider(*actions))
    assert (
        len(row["stages"]) == 1 and row["followup_skipped"] == "INITIAL_NOT_REVIEWABLE"
    )


def test_explicit_review_can_be_resolved_by_followup(dataset):
    row = execute(dataset, Provider(REVIEW, read(0), decision()))
    assert row["initial_decision"]["status"] == "needs_review"
    assert row["decision"]["status"] == "completed"


def test_tool_budget_is_shared_and_replayed_calls_are_not_free_new_quota(dataset):
    tools = ToolLimits(max_calls=1)
    settings = ReviewConfig(
        initial=AgentConfig(tools=tools), followup=AgentConfig(tools=tools)
    )
    row = execute(dataset, Provider(read(0), decision(), read(1)), settings=settings)
    assert row["decision"]["reason"] == "FINAL_ACTION_REQUIRED"
    assert len(row["tool_calls"]) == 1
    assert row["stages"][1]["event"]["control_events"][0]["remaining_tool_calls"] == 0


def test_source_character_budget_does_not_reset_between_agents(dataset):
    tools = ToolLimits(max_returned_characters=20)
    settings = ReviewConfig(
        initial=AgentConfig(tools=tools), followup=AgentConfig(tools=tools)
    )
    row = execute(dataset, Provider(read(0), decision(), read(1)), settings=settings)
    assert row["decision"]["status"] != "completed"
    assert row["tool_calls"][-1]["result"]["status"] == "budget_exceeded"


def test_followup_stage_limit_is_finite(dataset):
    settings = ReviewConfig(followup=AgentConfig(max_steps=1))
    row = execute(dataset, Provider(read(0), decision(), read(1)), settings=settings)
    assert row["decision"]["reason"] == "FINAL_ACTION_REQUIRED"
    assert row["model_calls"] == 3


def test_global_budget_exhaustion_preserves_last_actual_prompt_for_audit(dataset):
    row = execute(dataset, Provider(read(0), decision()), config=RunConfig(max_calls=2))
    assert row["decision"]["reason"] == "RUN_BUDGET_EXCEEDED"
    assert row["model_calls"] == 2 and len(row["stages"]) == 2
    assert row["stages"][1]["event"]["model_calls"] == 0
    assert trace_coverage(dataset.inputs[0], row, row["strategy"])[:2] == ({0}, {0})


def test_followup_token_limit_does_not_fallback_or_send_over_budget(dataset):
    row = execute(
        dataset,
        Provider(read(0), decision()),
        settings=ReviewConfig(followup=AgentConfig(max_reserved_tokens=1)),
    )
    assert row["decision"]["reason"] == "CASE_TOKEN_BUDGET"
    assert row["model_calls"] == 2
    assert trace_coverage(dataset.inputs[0], row, row["strategy"])[:2] == ({0}, {0})


def test_repeat_guard_counts_requests_from_both_stages(dataset):
    row = execute(dataset, Provider(read(0), read(0), decision(), read(0)))
    assert row["decision"]["reason"] == "REPEATED_TOOL_REQUEST"
    assert len(row["tool_calls"]) == 2


@pytest.mark.parametrize("tamper", ["case", "text", "audit", "history"])
def test_continuation_rejects_cross_input_or_fabricated_evidence(dataset, tamper):
    config = RunConfig()
    row = execute_agent(
        dataset.inputs[0],
        Provider(read(0), decision()),
        config,
        Budget(config),
        settings=AgentConfig(),
        policy="v4",
    )
    if tamper == "case":
        row["case_id"] = "different"
    elif tamper == "text":
        row["tool_calls"][0]["result"]["passages"][0]["text"] = "invented source"
    elif tamper == "audit":
        row["tool_events"][0]["result_sha256"] = "0" * 64
    else:
        for message in row["transcript"]:
            if message["role"] == "user" and "tool_result" in message["content"]:
                message["content"] = json.dumps({"tool_result": {"fabricated": True}})
    with pytest.raises(ValueError):
        execute_agent(
            dataset.inputs[0],
            Provider(),
            config,
            Budget(config),
            settings=AgentConfig(),
            policy="v4",
            continuation=AgentContinuation(row, "Check", True),
        )


def test_profiles_freeze_v4_and_enforce_shared_tool_permissions():
    assert (
        execution_profile("agent", AgentConfig(), "v4")["prompt_sha256"]
        == "980d3f7b93ca09a4bb5de72ff064327b88f22fe8f0da040873d4f9c7d281d35b"
    )
    with pytest.raises(ValidationError):
        ReviewConfig(followup=AgentConfig(tools=ToolLimits(max_calls=1)))
    assert (
        review_profile("self", ReviewConfig())["prompt_sha256"]
        != review_profile("reviewer", ReviewConfig())["prompt_sha256"]
    )


def test_persisted_review_run_works_with_independent_scorer_and_source_audit(
    dataset, tmp_path
):
    prepared = tmp_path / "data"
    write_split(tmp_path, "data", dataset)
    settings = ReviewConfig()
    output = tmp_path / "run"
    run(
        prepared / "inputs.jsonl",
        output,
        provider=Provider(read(0), decision(), read(1), decision((0, 1))),
        public_provider={"model": "fake"},
        config=RunConfig(concurrency=1),
        case_limit=1,
        task_executor=partial(execute_review, settings=settings),
        execution_profile=review_profile("reviewer", settings),
    )
    score = analyze(prepared, output, tmp_path / "score")
    report = audit(prepared, tmp_path / "evidence", run_dir=output)
    assert score["runtime"]["usage"]["attempts"] == 4
    assert report["metrics"]["tool_calls"] == 2


def test_comparison_freezes_before_calls_and_stops_after_first_429(dataset, tmp_path):
    prepared = tmp_path / "data"
    write_split(tmp_path, "data", dataset)
    output = tmp_path / "comparison"

    class LimitedProvider(Provider):
        def complete(self, messages, **kwargs):
            assert (output / "protocol.json").exists()
            return super().complete(messages, **kwargs)

    result = compare_reviews(
        prepared / "inputs.jsonl",
        output,
        provider=LimitedProvider(ProviderError("HTTP_429", retryable=True)),
        public_provider={"model": "fake"},
        config=RunConfig(concurrency=1, max_rate_limit_events=1),
        settings=ReviewConfig(),
        cases=1,
    )
    assert result["status"] == "stopped" and result["unrun_modes"] == ["reviewer"]
    assert not (output / "reviewer").exists()
