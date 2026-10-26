import copy
import json

import pytest

from app.verification.baseline import Budget, RunConfig
from app.verification.provider import Completion
from app.verification.review import ReviewConfig, execute_review
from app.verification.review_runner import compare_reviews
from eval.contract_nli.analyze_review import analyze_reviews, validate_stages
from eval.contract_nli.prepare import write_split

READ = {"kind": "tool", "request": {"operation": "read_spans", "span_ids": [0]}}
DECISION = {
    "kind": "decision",
    "label": "Entailment",
    "evidence_span_ids": [0],
    "reason": "Source.",
}


class Provider:
    def __init__(self, *actions):
        self.actions = list(actions)

    def complete(self, messages, **kwargs):
        return Completion(
            json.dumps(self.actions.pop(0)),
            "fake",
            "id",
            "stop",
            {"prompt_tokens": 10, "completion_tokens": 5},
        )


def test_two_arm_analysis_counts_revisions_without_dropping_cases(dataset, tmp_path):
    write_split(tmp_path, "data", dataset)
    data = tmp_path / "data"
    experiment = tmp_path / "experiment"
    compare_reviews(
        data / "inputs.jsonl",
        experiment,
        provider=Provider(
            READ,
            DECISION,
            DECISION,
            READ,
            DECISION,
            {"kind": "tool", "request": {"operation": "read_spans", "span_ids": [1]}},
            {**DECISION, "evidence_span_ids": [0, 1]},
        ),
        public_provider={"model": "fake"},
        config=RunConfig(concurrency=1),
        settings=ReviewConfig(),
        cases=1,
    )
    report = analyze_reviews(data, experiment, tmp_path / "analysis")
    assert report["results"]["self"]["stage_model_calls"] == {
        "initial": 2,
        "followup": 1,
    }
    reviewer = report["results"]["reviewer"]
    assert reviewer["stage_model_calls"] == {"initial": 2, "followup": 2}
    transition = reviewer["transitions"][0]
    assert transition["initial_label_correct"] and transition["final_label_correct"]
    assert transition["initial_joint_exact"] and not transition["final_joint_exact"]
    assert reviewer["final_evidence"]["tool_calls"] == 2


@pytest.mark.parametrize(
    "change", ["roles", "decision", "attempts", "budget", "ledger"]
)
def test_stage_audit_rejects_inconsistent_nested_records(dataset, change):
    config = RunConfig()
    row = execute_review(
        dataset.inputs[0],
        Provider(READ, DECISION, DECISION),
        config,
        Budget(config),
        settings=ReviewConfig(),
    )
    row = copy.deepcopy(row)
    if change == "roles":
        row["stages"][1]["role"] = "self"
    elif change == "decision":
        row["initial_decision"] = {**row["initial_decision"], "reason": "tampered"}
    elif change == "attempts":
        row["attempts"] = []
    elif change == "budget":
        row["reserved_tokens"] += 1
    else:
        row["tool_events"] = []
    with pytest.raises(ValueError):
        validate_stages(dataset.inputs[0], row, "reviewer")


def test_failed_outer_run_without_stages_is_explicitly_countable(dataset):
    assert (
        validate_stages(
            dataset.inputs[0], {"decision": {"status": "failed"}}, "reviewer"
        )
        is None
    )
    with pytest.raises(ValueError):
        validate_stages(
            dataset.inputs[0], {"decision": {"status": "completed"}}, "reviewer"
        )
