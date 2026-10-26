import json
from functools import partial

import pytest

from app.verification.agent import AgentConfig, execute_agent, execution_profile
from app.verification.baseline import Budget, RunConfig, run
from app.verification.models import VerificationDecision
from app.verification.provider import Completion
from app.verification.tools import DocumentTools
from eval.contract_nli.prepare import write_split
from eval.contract_nli.retrieval_audit import (
    audit,
    case_diagnostic,
    coverage,
    summarize,
    trace_coverage,
)


class Provider:
    def __init__(self, actions):
        self.actions = list(actions)

    def complete(self, *args, **kwargs):
        return Completion(
            json.dumps(self.actions.pop(0)), "synthetic", "id", "stop", {}
        )


def test_partial_pages_merge_but_unknown_and_forged_source_fail(dataset):
    task = dataset.inputs[0]
    tools = DocumentTools(task)
    first = tools.execute({"operation": "read_document", "length": 7}).model_dump(
        mode="json"
    )
    second = tools.execute(
        {"operation": "read_document", "start": 7, "length": 8}
    ).model_dump(mode="json")
    assert coverage(task, [first]) == (set(), 7)
    assert coverage(task, [first, second, first]) == ({0}, 15)
    first["passages"][0]["text"] = "forged!"
    with pytest.raises(ValueError, match="differs"):
        coverage(task, [first])
    second["document_id"] = "other"
    with pytest.raises(ValueError, match="identity"):
        coverage(task, [second])


def test_reference_candidate_ids_are_not_visible_source(dataset):
    task = dataset.inputs[0]
    raw = (
        DocumentTools(task)
        .execute({"operation": "find_references", "span_id": 0})
        .model_dump(mode="json")
    )
    raw["references"] = [
        {
            "mention": "Section 1",
            "start": 0,
            "end": 9,
            "target_span_ids": [0, 1],
            "status": "candidate",
            "total_targets": 2,
            "more_targets": False,
        }
    ]
    assert coverage(task, [raw]) == (set(), 0)


def test_tool_read_at_last_step_is_returned_but_not_submitted(dataset):
    config = RunConfig()
    provider = Provider(
        [{"kind": "tool", "request": {"operation": "read_spans", "span_ids": [0]}}]
    )
    row = execute_agent(
        dataset.inputs[0],
        provider,
        config,
        Budget(config),
        settings=AgentConfig(max_steps=1),
    )
    returned, submitted, chars, calls, unsent = trace_coverage(
        dataset.inputs[0], row, "single-agent-tools"
    )
    assert returned == {0} and submitted == set() and chars == 0
    assert calls == unsent == 1
    diagnosis = case_diagnostic(
        dataset.inputs[0],
        dataset.gold[0],
        returned,
        submitted,
        chars,
        decision=VerificationDecision.model_validate(row["decision"]),
    )
    assert diagnosis["gold_retrieved_not_submitted"] == [0]
    assert diagnosis["gold_not_retrieved"] == []


def test_submitted_evidence_omission_differs_from_retrieval_miss(dataset):
    decision = VerificationDecision(
        case_id=dataset.inputs[0].case_id, status="completed", label="NotMentioned"
    )
    row = case_diagnostic(
        dataset.inputs[0], dataset.gold[0], {0}, {0}, 15, decision=decision
    )
    assert row["gold_submitted_not_cited"] == [0]
    assert not row["gold_not_retrieved"]
    metrics = summarize([row])
    assert metrics["submitted_span_micro_recall"] == 1
    assert metrics["completed_label_errors_with_all_gold_submitted"] == 1


def test_notmentioned_is_excluded_from_recall_not_perfect_retrieval(dataset):
    row = case_diagnostic(dataset.inputs[2], dataset.gold[2], set(), set(), 0)
    metrics = summarize([row])
    assert metrics["evidence_eligible_cases"] == 0
    assert metrics["submitted_span_micro_recall"] is None
    assert metrics["all_gold_submitted_rate"] is None


def test_audit_reconstructs_submitted_context_and_detects_tampering(dataset):
    config = RunConfig()
    provider = Provider(
        [
            {"kind": "tool", "request": {"operation": "read_spans", "span_ids": [0]}},
            {
                "kind": "final",
                "status": "completed",
                "label": "Entailment",
                "evidence_span_ids": [0],
                "reason": "Source.",
            },
        ]
    )
    event = execute_agent(
        dataset.inputs[0], provider, config, Budget(config), settings=AgentConfig()
    )
    assert trace_coverage(dataset.inputs[0], event, "single-agent-tools")[:3] == (
        {0},
        {0},
        15,
    )
    event["attempts"][-1]["messages_sha256"] = "0" * 64
    with pytest.raises(ValueError, match="reconstructed"):
        trace_coverage(dataset.inputs[0], event, "single-agent-tools")
    event["tool_events"][0]["result_sha256"] = "0" * 64
    with pytest.raises(ValueError, match="audit hash"):
        trace_coverage(dataset.inputs[0], event, "single-agent-tools")


def test_full_prompt_without_any_call_is_not_counted_as_submitted(dataset):
    task = dataset.inputs[0]
    assert (
        trace_coverage(task, {"attempts": []}, "full-contract-single-model")[1] == set()
    )
    assert trace_coverage(task, {"attempts": [{}]}, "full-contract-single-model")[
        1
    ] == {0, 1}


def test_offline_audit_and_actual_run_audit_are_separate_from_model(dataset, tmp_path):
    write_split(tmp_path, "dev", dataset)
    report = audit(tmp_path / "dev", tmp_path / "offline")
    assert report["provenance"]["model_calls"] == 0
    assert report["metrics"]["submitted_span_micro_recall"] == 1
    assert report["metrics"]["gold_submitted_not_cited"] is None
    assert len(report["by_hypothesis"]) == 3
    settings = AgentConfig()
    provider = Provider(
        [{"kind": "final", "status": "needs_review", "reason": "Insufficient."}] * 3
    )
    run(
        tmp_path / "dev/inputs.jsonl",
        tmp_path / "run",
        provider=provider,
        public_provider={},
        config=RunConfig(concurrency=1),
        task_executor=partial(execute_agent, settings=settings, mode="fixed"),
        execution_profile=execution_profile("fixed", settings),
    )
    actual = audit(tmp_path / "dev", tmp_path / "actual", run_dir=tmp_path / "run")
    assert actual["metrics"]["status_counts"] == {"needs_review": 3}
    assert actual["metrics"]["gold_submitted_not_cited"] == 2
    assert actual["metrics"]["submitted_span_micro_recall"] == 1
    with pytest.raises(ValueError, match="exists"):
        audit(tmp_path / "dev", tmp_path / "actual")
    gold = tmp_path / "dev/gold.jsonl"
    gold.write_bytes(gold.read_bytes() + b"\n")
    with pytest.raises(ValueError, match="gold hash"):
        audit(tmp_path / "dev", tmp_path / "bad")


def test_development_audit_rejects_test_split(dataset, tmp_path):
    write_split(tmp_path, "dev", dataset)
    path = tmp_path / "dev/manifest.json"
    manifest = json.loads(path.read_text())
    manifest["split"] = "test"
    path.write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match="test labels"):
        audit(tmp_path / "dev", tmp_path / "audit")
