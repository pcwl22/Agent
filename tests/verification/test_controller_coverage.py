"""Controller pre-reading, source provenance and exact citations without network."""

import hashlib
from copy import deepcopy

import pytest
from test_direct_action_chain import CONFIG, opener, pilot_dataset

from app.verification import controller_coverage as covered
from app.verification.agent import AgentConfig
from app.verification.baseline import Budget, RunConfig
from app.verification.models import EvidenceSpan, VerificationInput
from app.verification.tools import ToolLimits
from scripts import probe_direct_action_chain as chain
from scripts import run_coordinate_contract_pilot as pilot


def long_task():
    original = chain.task()
    text = original.text + "\n" + "x" * 20000
    return VerificationInput(
        **{
            **original.model_dump(),
            "case_id": "public:long:1",
            "text": text,
            "document_sha256": hashlib.sha256(text.encode()).hexdigest(),
            "spans": (
                EvidenceSpan(span_id=0, start=0, end=56),
                EvidenceSpan(span_id=7, start=7990, end=8030),
                EvidenceSpan(span_id=8, start=15990, end=16020),
            ),
        }
    )


def decision(task):
    span = task.spans[1]
    return {
        "kind": "decision",
        "answer": {
            "outcome": "Entailment",
            "citations": [
                {
                    "span_id": span.span_id,
                    "quote": task.text[span.start : span.end],
                    "start": span.start,
                    "end": span.end,
                }
            ],
            "reason": "The provided source supports the claim.",
        },
    }


def prepare(tmp_path):
    root = tmp_path / "probe"
    task = long_task()
    chain.prepare(
        root,
        chain.make_provider(CONFIG, "controller-covered-v1").public(),
        initial_protocol="controller-covered-v1",
        verification_task=task,
    )
    return root, task


def event(root):
    return pilot.records(root)[0]


def test_full_coverage_and_cross_chunk_spans_precede_one_model_call(
    tmp_path, monkeypatch
):
    root, task = prepare(tmp_path)
    sent = opener(monkeypatch, [decision(task)])
    result = chain.execute(root, CONFIG)
    saved = event(root)
    assert result["chain_gate_passed"] and len(sent) == 1
    assert len(saved["tool_calls"]) == 3 and all(
        c["step"] == 0 for c in saved["tool_calls"]
    )
    assert saved["model_calls"] == saved["steps"] == 1
    assert saved["source_preparation"]["controller_source_view"]["coverage"] == [
        [0, len(task.text)]
    ]
    assert {
        s["span_id"]
        for s in saved["source_preparation"]["controller_source_view"]["spans"]
    } == {0, 7, 8}
    assert saved["protocol_output"] == decision(task)
    assert saved["citation_position_checks"][0]["valid"]
    assert "controller_source_view" in sent[0]["messages"][-2]["content"]
    assert chain.audit(root, root / "recheck") == result


@pytest.mark.parametrize("mutation", ["position", "quote", "unknown", "tool"])
def test_prepared_source_does_not_relax_output_gates(tmp_path, monkeypatch, mutation):
    root, task = prepare(tmp_path)
    action = decision(task)
    if mutation == "position":
        action["answer"]["citations"][0]["end"] += 1
    elif mutation == "quote":
        action["answer"]["citations"][0]["quote"] = "Invented statement"
    elif mutation == "unknown":
        action["answer"]["citations"][0]["source"] = "extra"
    else:
        action = {
            "kind": "tool",
            "request": {"operation": "read_spans", "span_ids": [0]},
        }
    sent = opener(monkeypatch, [action])
    result = chain.execute(root, CONFIG)
    assert not result["chain_gate_passed"] and len(sent) == 1
    assert result["decision_status"] == "failed"
    assert chain.audit(root, root / "recheck") == result


@pytest.mark.parametrize("mutation", ["sequence", "view", "control"])
def test_preparation_audit_independently_rejects_tampering(
    tmp_path, monkeypatch, mutation
):
    root, task = prepare(tmp_path)
    opener(monkeypatch, [decision(task)])
    chain.execute(root, CONFIG)
    saved = deepcopy(event(root))
    if mutation == "sequence":
        saved["tool_calls"][0]["step"] = 1
    elif mutation == "view":
        saved["source_preparation"]["controller_source_view"]["spans"][1]["text"] = (
            "fabricated"
        )
    else:
        saved["control_events"][0]["remaining_tool_calls"] += 1
    plan = chain.read(root / "plan.json")
    with pytest.raises(ValueError):
        covered.audit_stages(
            task,
            saved,
            AgentConfig.model_validate(plan["settings"]),
            RunConfig(**plan["config"]),
        )


@pytest.mark.parametrize("failure", ["tools", "characters", "context"])
def test_preparation_limits_halt_before_any_model_request(failure):
    task = long_task()
    config = RunConfig(
        concurrency=1,
        max_attempts=1,
        max_calls=6,
        context_token_limit=100 if failure == "context" else 131072,
    )
    settings = AgentConfig(
        tools=ToolLimits(
            max_calls=1 if failure == "tools" else 16,
            max_returned_characters=100 if failure == "characters" else 40000,
        )
    )

    class Never:
        def complete(self, *args, **kwargs):
            pytest.fail("preparation limit allowed network call")

    saved = covered.execute_initial(
        task, Never(), config, Budget(config), settings=settings
    )
    assert saved["model_calls"] == 0 and saved["decision"]["status"] != "completed"
    covered.audit_stages(task, saved, settings, config)


def test_view_requires_original_source_and_matching_identity():
    task = long_task()
    from app.verification.tools import DocumentTools

    result = (
        DocumentTools(task)
        .execute({"operation": "read_document", "start": 0, "length": 8000})
        .model_dump(mode="json")
    )
    assert not covered.view(task, [result])["controller_source_view"][
        "full_source_coverage"
    ]
    result["passages"][0]["text"] = "fabricated"
    with pytest.raises(ValueError, match="original"):
        covered.view(task, [result])


def test_covered_public_pilot_scores_fixed_cohort_and_preserves_gold_isolation(
    tmp_path, monkeypatch
):
    from pathlib import Path

    dataset, tasks = pilot_dataset(tmp_path)
    root = tmp_path / "pilot"
    read_bytes = Path.read_bytes

    def no_gold(path):
        assert path.name != "gold.jsonl"
        return read_bytes(path)

    with monkeypatch.context() as guard:
        guard.setattr(Path, "read_bytes", no_gold)
        pilot.prepare(
            dataset, root, CONFIG, count=2, initial_protocol="controller-covered-v1"
        )
        sent = opener(
            guard,
            [
                {
                    "kind": "decision",
                    "answer": {
                        "outcome": "Entailment",
                        "citations": [{"span_id": 0, "quote": tasks[0].text[:56]}],
                        "reason": "Source permits access.",
                    },
                },
                {"kind": "review", "reason": "The full source remains ambiguous."},
            ],
        )
        state = pilot.execute(root, CONFIG)
    assert state["status"] == "finished" and len(sent) == 2
    result = pilot.audit(root, root / "audit")
    assert (
        result["full_source_coverage_cases"] == 2 and result["protocol_completed"] == 1
    )
    assert (
        result["metrics"]["accuracy"]
        == result["metrics"]["joint_exact_accuracy"]
        == 0.5
    )
    diagnostics = chain.read(root / "audit/diagnostics.json")
    assert all(
        d["submitted_source_characters"] == len(tasks[0].text) for d in diagnostics
    )
    assert result == pilot.audit(root, root / "recheck")
