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
from app.verification.models import VerificationDecision
from app.verification.provider import Completion
from eval.contract_nli.retrieval_audit import trace_coverage

READ = {"kind": "tool", "request": {"operation": "read_spans", "span_ids": [0]}}
DECISION = {
    "kind": "decision",
    "label": "Entailment",
    "evidence_span_ids": [0],
    "reason": "Source.",
}
REVIEW = {"kind": "review", "reason": "Insufficient evidence."}
INVALID = {
    "kind": "tool",
    "request": {"operation": "read_neighbors", "span_id": 0, "after": 4},
}


class Provider:
    def __init__(self, *actions, finish="stop"):
        self.actions = list(actions)
        self.prompts = []
        self.finish = finish

    def complete(self, messages, **kwargs):
        self.prompts.append(copy.deepcopy(messages))
        action = self.actions.pop(0)
        return Completion(
            action if isinstance(action, str) else json.dumps(action),
            "fake",
            "id",
            self.finish,
            {},
        )


def execute(dataset, provider, settings=None):
    config = RunConfig()
    return execute_agent(
        dataset.inputs[0],
        provider,
        config,
        Budget(config),
        settings=settings or AgentConfig(),
        policy="v4",
    )


@pytest.mark.parametrize(
    "label,ids", [("Entailment", [0]), ("Contradiction", [0]), ("NotMentioned", [])]
)
def test_controller_derives_status_and_keeps_persisted_decision_contract(
    dataset, label, ids
):
    row = execute(
        dataset, Provider(READ, {**DECISION, "label": label, "evidence_span_ids": ids})
    )
    decision = VerificationDecision.model_validate(row["decision"])
    assert decision.status == "completed" and decision.label == label
    assert decision.case_id == dataset.inputs[0].case_id
    assert list(decision.evidence_span_ids) == ids
    assert trace_coverage(dataset.inputs[0], row, "single-agent-tools")[:2] == (
        {0},
        {0},
    )


def test_review_needs_no_source_and_cannot_claim_a_label(dataset):
    row = execute(dataset, Provider(REVIEW))
    assert row["decision"] == {
        "schema_version": "contract-verification-decision/v1",
        "case_id": dataset.inputs[0].case_id,
        "status": "needs_review",
        "label": None,
        "evidence_span_ids": [],
        "reason": REVIEW["reason"],
    }
    assert not row["tool_calls"]


@pytest.mark.parametrize(
    "action",
    [
        {**DECISION, "status": "completed"},
        {**DECISION, "kind": "final", "status": "Contradiction"},
        {**DECISION, "kind": "final", "status": "completed"},
        {**REVIEW, "label": None},
        {**REVIEW, "evidence_span_ids": []},
        {**DECISION, "case_id": "spoofed"},
        {**DECISION, "evidence_span_ids": [True]},
        {"kind": "decision", "label": "NotMentioned", "reason": "Absent."},
        {**DECISION, "label": None},
        '{"kind":"review","kind":"decision"}',
        "not JSON",
    ],
)
def test_invalid_final_actions_are_not_coerced_or_retried(dataset, action):
    row = execute(dataset, Provider(action, REVIEW))
    assert row["decision"]["reason"] == "INVALID_AGENT_ACTION"
    assert row["decision"]["status"] == "failed"
    assert row["model_calls"] == 1 and row["parameter_repairs"] == 0


@pytest.mark.parametrize(
    "label,ids",
    [
        ("Entailment", []),
        ("Contradiction", []),
        ("NotMentioned", [0]),
        ("Entailment", [999]),
    ],
)
def test_normalization_still_requires_valid_label_and_evidence(dataset, label, ids):
    row = execute(
        dataset, Provider(READ, {**DECISION, "label": label, "evidence_span_ids": ids})
    )
    assert row["decision"]["reason"] == "INVALID_FINAL_DECISION"
    assert row["decision"]["label"] is None


def test_unseen_citations_and_unread_notmentioned_remain_blocked(dataset):
    unseen = execute(dataset, Provider(READ, {**DECISION, "evidence_span_ids": [1]}))
    assert unseen["decision"]["reason"] == "EVIDENCE_NOT_OBSERVED"
    unread = execute(
        dataset,
        Provider({**DECISION, "label": "NotMentioned", "evidence_span_ids": []}),
    )
    assert unread["decision"]["reason"] == "SOURCE_NOT_OBSERVED"


def test_parameter_repair_and_final_slot_use_new_protocol(dataset):
    provider = Provider(INVALID, READ, DECISION)
    row = execute(dataset, provider, AgentConfig(max_steps=3))
    assert row["decision"]["status"] == "completed"
    assert row["parameter_repairs"] == 1 and len(row["tool_calls"]) == 1
    assert row["control_events"][-1]["phase"] == "final"
    assert "review action" in row["control_events"][-1]["instruction"]
    assert "needs_review" not in json.dumps(provider.prompts)
    assert trace_coverage(dataset.inputs[0], row, "single-agent-tools")[4] == 0


@pytest.mark.parametrize("last", [READ, INVALID])
def test_final_slot_never_fetches_more_evidence(dataset, last):
    row = execute(dataset, Provider(READ, last), AgentConfig(max_steps=2))
    assert row["decision"]["reason"] == "FINAL_ACTION_REQUIRED"
    assert len(row["tool_calls"]) == 1 and row["model_calls"] == 2


def test_truncated_output_is_not_accepted_even_if_json_is_valid(dataset):
    row = execute(dataset, Provider(REVIEW, finish="length"))
    assert row["decision"]["reason"] == "OUTPUT_NOT_COMPLETE"


def test_old_prompt_versions_and_fixed_control_are_frozen():
    settings = AgentConfig()
    assert (
        execution_profile("agent", settings, "v3")["prompt_sha256"]
        == "8422a04be8dc0d3eda8978c6f1c54dfc1873e0c59d5c031d57b4b550cbe40cdb"
    )
    assert execution_profile("fixed", settings, "v4") == execution_profile(
        "fixed", settings
    )
    assert (
        execution_profile("agent", settings)["prompt_version"]
        == "bounded-tool-agent-v2"
    )
    prompt = system_message("agent", "v4")
    schema = json.loads(prompt.split("Action JSON Schema:\n")[1])
    assert set(schema["discriminator"]["mapping"]) == {"tool", "decision", "review"}
    assert "needs_review" not in prompt and '"kind":"final"' not in prompt
