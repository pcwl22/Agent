import copy
import json

import pytest

from app.verification.agent import (
    AgentConfig,
    execute_agent,
    execution_profile,
    system_message,
)
from app.verification.baseline import Budget, RunConfig
from app.verification.provider import Completion, ProviderError
from app.verification.tools import ToolLimits
from eval.contract_nli.retrieval_audit import trace_coverage


def tool(**request):
    return {"kind": "tool", "request": request}


FINAL = {
    "kind": "final",
    "status": "completed",
    "label": "Entailment",
    "evidence_span_ids": [0],
    "reason": "Source.",
}
READ = tool(operation="read_spans", span_ids=[0])
INVALID = tool(operation="read_neighbors", span_id=0, after=4)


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
            action if isinstance(action, str) else json.dumps(action),
            "fake",
            "id",
            "stop",
            {},
        )


def execute(dataset, provider, settings=None, config=None, budget=None):
    config = config or RunConfig()
    return execute_agent(
        dataset.inputs[0],
        provider,
        config,
        budget or Budget(config),
        settings=settings or AgentConfig(),
        policy="v3",
    )


@pytest.mark.parametrize(
    "invalid",
    [
        INVALID,
        tool(operation="search_clauses", query="x" * 301),
        tool(operation="read_spans", span_ids=[True]),
    ],
)
def test_invalid_parameters_are_corrected_by_model_never_silently_clamped(
    dataset, invalid
):
    provider = Provider(invalid, READ, FINAL)
    row = execute(dataset, provider)
    assert row["decision"]["status"] == "completed"
    assert row["parameter_repairs"] == 1 and row["model_calls"] == 3
    assert (
        len(row["tool_calls"]) == 1
        and row["tool_calls"][0]["request"]["operation"] == "read_spans"
    )
    feedback = json.loads(provider.prompts[1][-2]["content"])["controller_error"]
    assert feedback["code"] == "INVALID_TOOL_ARGUMENTS"
    assert "input" not in feedback["errors"][0]
    assert row["attempts"][0]["error_code"] == "INVALID_TOOL_ARGUMENTS"
    assert trace_coverage(dataset.inputs[0], row, "single-agent-tools")[:2] == (
        {0},
        {0},
    )


def test_repair_limit_stops_third_invalid_action(dataset):
    provider = Provider(INVALID, INVALID, INVALID, READ, FINAL)
    row = execute(dataset, provider)
    assert row["decision"]["reason"] == "PARAMETER_REPAIR_BUDGET"
    assert row["parameter_repairs"] == 2 and row["model_calls"] == 3
    assert not row["tool_calls"]


@pytest.mark.parametrize(
    "action",
    [
        "not JSON",
        '{"kind":"tool","kind":"final"}',
        tool(operation="exec", command="unknown"),
        {**READ, "case_id": "spoofed"},
        {**FINAL, "status": "Contradiction", "label": "Contradiction"},
        {**FINAL, "status": "NotMentioned", "label": None, "evidence_span_ids": []},
        {"tool": {"request": {"operation": "read_spans", "span_ids": [0]}}},
    ],
)
def test_only_known_tool_argument_errors_can_be_repaired(dataset, action):
    row = execute(dataset, Provider(action, READ, FINAL))
    assert row["decision"]["reason"] == "INVALID_AGENT_ACTION"
    assert row["model_calls"] == 1 and row["parameter_repairs"] == 0
    assert not row["tool_calls"]


@pytest.mark.parametrize(
    "settings,config",
    [
        (AgentConfig(max_steps=2), RunConfig()),
        (AgentConfig(max_model_calls=2), RunConfig()),
        (AgentConfig(), RunConfig(max_calls=2)),
        (AgentConfig(tools=ToolLimits(max_calls=1)), RunConfig()),
    ],
)
def test_last_step_or_call_is_final_with_previous_source_in_prompt(
    dataset, settings, config
):
    provider = Provider(READ, FINAL)
    row = execute(dataset, provider, settings, config)
    assert row["decision"]["status"] == "completed"
    assert (
        json.loads(provider.prompts[-1][-1]["content"])["controller"]["phase"]
        == "final"
    )
    assert trace_coverage(dataset.inputs[0], row, "single-agent-tools")[4] == 0


@pytest.mark.parametrize("last", [READ, INVALID])
def test_last_step_refuses_valid_and_invalid_tool_requests_without_extra_calls(
    dataset, last
):
    row = execute(dataset, Provider(READ, last, FINAL), AgentConfig(max_steps=2))
    assert row["decision"]["reason"] == "FINAL_ACTION_REQUIRED"
    assert row["model_calls"] == 2 and len(row["tool_calls"]) == 1
    assert row["parameter_repairs"] == 0
    assert trace_coverage(dataset.inputs[0], row, "single-agent-tools")[4] == 0


def test_single_step_does_not_fetch_evidence_that_cannot_be_submitted(dataset):
    row = execute(dataset, Provider(READ), AgentConfig(max_steps=1))
    assert (
        row["decision"]["reason"] == "FINAL_ACTION_REQUIRED" and not row["tool_calls"]
    )


def test_transport_retry_can_spend_final_slot_but_never_fetches_unused_text(
    dataset, monkeypatch
):
    config = RunConfig()
    budget = Budget(config)
    monkeypatch.setattr(budget.stopped, "wait", lambda _: None)
    row = execute(
        dataset,
        Provider(ProviderError("CONNECTION_ERROR", retryable=True), READ),
        AgentConfig(max_model_calls=2),
        config,
        budget,
    )
    assert (
        row["model_calls"] == 2 and row["decision"]["reason"] == "FINAL_ACTION_REQUIRED"
    )
    assert not row["tool_calls"]


def test_repair_does_not_bypass_citation_visibility(dataset):
    row = execute(dataset, Provider(INVALID, READ, {**FINAL, "evidence_span_ids": [1]}))
    assert row["decision"]["reason"] == "EVIDENCE_NOT_OBSERVED"
    assert row["parameter_repairs"] == 1


def test_v2_and_fixed_prompt_hashes_remain_frozen():
    settings = AgentConfig()
    assert (
        execution_profile("agent", settings)["prompt_sha256"]
        == "5baf1b9934f3cab7c58a8537daf91d72a37017e40c2ecb7b2408b7b3d2e9e95c"
    )
    assert (
        execution_profile("fixed", settings)["prompt_sha256"]
        == "1bf3a87b449bb2d8456b5cae510c671033b162e99b604e4d970a8233b328a6c2"
    )
    assert (
        execution_profile("agent", settings, "v3")["prompt_version"]
        == "bounded-tool-agent-v3"
    )
    assert "Boolean AND/OR/NOT" in system_message("agent", "v3")
    assert execution_profile("fixed", settings, "v3") == execution_profile(
        "fixed", settings
    )
