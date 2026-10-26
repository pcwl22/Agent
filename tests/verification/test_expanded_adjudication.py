import copy
import json

import pytest

from app.verification.adjudication import AdjudicationConfig, adjudication_profile
from app.verification.adjudication_runner import compare_adjudication
from app.verification.baseline import RunConfig, read_inputs, run
from app.verification.provider import Completion
from eval.contract_nli.analyze_adjudication import analyze_paired
from eval.contract_nli.dataset import parse_split
from eval.contract_nli.prepare import write_split
from eval.contract_nli.revision_metrics import revision_metrics


class ReviewProvider:
    def __init__(self):
        self.calls = 0

    def complete(self, messages, **kwargs):
        self.calls += 1
        if '"Adjudication"' in messages[0]["content"]:
            answer = {
                "kind": "adjudication",
                "choice": "adopt",
                "reason": "Unresolved.",
            }
        elif '"Assessment"' in messages[0]["content"]:
            answer = {
                "kind": "assessment",
                "proposal": {"outcome": "needs_review", "reason": "Unresolved."},
            }
        else:
            answer = {"kind": "review", "reason": "Unresolved."}
        return Completion(
            json.dumps(answer),
            "fake",
            "id",
            "stop",
            {"prompt_tokens": 10, "completion_tokens": 5},
        )


def test_nonprefix_whole_document_pair_and_gold_evaluation(source_payload, tmp_path):
    for docid in (2, 3):
        doc = copy.deepcopy(source_payload["documents"][0])
        doc["id"] = docid
        source_payload["documents"].append(doc)
    dataset = parse_split(source_payload, "dev")
    write_split(tmp_path, "data", dataset)
    provider = ReviewProvider()
    compare_adjudication(
        tmp_path / "data/inputs.jsonl",
        tmp_path / "run",
        provider=provider,
        public_provider={"model": "fake"},
        config=RunConfig(concurrency=1),
        settings=AdjudicationConfig(),
        cases=None,
        document_ids=("3", "2"),
        versions=("v3",),
    )
    tasks = read_inputs(tmp_path / "run/initial/inputs.jsonl")
    assert [t.document_id for t in tasks] == ["2"] * 3 + ["3"] * 3
    assert provider.calls == 30
    result = analyze_paired(tmp_path / "data", tmp_path / "run", tmp_path / "analysis")
    assert result["actual_model_calls"] == 30
    assert (
        result["results"]["reviewer"]["revision_metrics"]["initial_correct_lost_rate"]
        is None
    )
    assert result["results"]["initial"]["summary"]["metrics"]["cases"] == 6
    assert {
        doc: metrics["cases"]
        for doc, metrics in result["results"]["initial"]["per_document_metrics"].items()
    } == {"2": 3, "3": 3}
    assert (
        result["results"]["self"]["revision_metrics"]["counts"][
            "regressed_to_wrong_label"
        ]
        == 0
    )


@pytest.mark.parametrize(
    "ids,limit", [((), None), (("unknown",), None), (("1", "1"), None), (("1",), 1)]
)
def test_selection_rejects_empty_unknown_duplicate_and_partial_documents(
    dataset, tmp_path, ids, limit
):
    inputs = tmp_path / "inputs.jsonl"
    inputs.write_text(
        "\n".join(t.model_dump_json() for t in dataset.inputs), encoding="utf-8"
    )
    provider = ReviewProvider()
    with pytest.raises(ValueError):
        run(
            inputs,
            tmp_path / "base",
            provider=provider,
            public_provider={},
            config=RunConfig(),
            document_ids=ids,
            case_limit=limit,
        )
    with pytest.raises(ValueError):
        compare_adjudication(
            inputs,
            tmp_path / "paired",
            provider=provider,
            public_provider={},
            config=RunConfig(concurrency=1),
            settings=AdjudicationConfig(),
            cases=limit,
            document_ids=ids,
            versions=("v3",),
        )
    assert provider.calls == 0


def test_revision_rates_distinguish_wrong_labels_failures_and_recoveries(dataset):
    gold = dataset.gold
    initial = []
    final = []
    for i, t in enumerate(dataset.inputs):
        good = {
            "case_id": t.case_id,
            "status": "completed",
            "label": gold[i].label,
            "evidence_span_ids": list(gold[i].evidence_span_ids),
        }
        bad = {"case_id": t.case_id, "status": "failed", "reason": "EXECUTION_FAILURE"}
        if i == 0:
            initial.append(good)
            final.append({**good, "label": "Contradiction"})
        elif i == 1:
            initial.append(good)
            final.append(bad)
        else:
            initial.append(bad)
            final.append(good)
    result = revision_metrics(dataset.inputs, gold, initial, final)
    assert result["counts"]["regressed_to_wrong_label"] == 1
    assert result["counts"]["regressed_to_no_decision"] == 1
    assert result["counts"]["recovered_no_decision"] == 1
    assert result["counts"]["joint_gained"] == 1 and result["counts"]["joint_lost"] == 2
    assert result["initial_correct_lost_rate"] == 1
    assert result["wrong_label_introduced_rate"] == 0.5


def test_frozen_compact_prompts_and_settings_unchanged():
    from pathlib import Path

    snapshot = Path(
        "eval/contract_nli/results/p4_adjudication_v2_v3_paired3_20261005.json"
    )
    record = json.loads(snapshot.read_text(encoding="utf-8"))
    # Hashes are independently pinned from the preceding frozen experiment.
    assert (
        adjudication_profile("reviewer", AdjudicationConfig(), "v3")["prompt_sha256"]
        == "4f035639487fbc795894f1a0c4a1d524bf67d01ec3c35b1e1ac2603ffc6d8ac3"
    )
    assert (
        record["results"]["v3-reviewer"]["summary"]["provenance"]["prompt_version"]
        == "structured-reviewer-adjudication-v3"
    )


def test_no_decision_to_wrong_label_is_not_hidden_by_zero_denominator(dataset):
    final = [
        {
            "case_id": g.case_id,
            "status": "completed",
            "label": g.label,
            "evidence_span_ids": list(g.evidence_span_ids),
        }
        for g in dataset.gold
    ]
    final[0].update(label="NotMentioned", evidence_span_ids=[])
    result = revision_metrics(dataset.inputs, dataset.gold, [], final)
    assert result["counts"]["no_decision_to_wrong_label"] == 1
    assert result["counts"]["recovered_no_decision"] == 2
    assert result["wrong_label_introduced_rate"] is None


def test_controller_stopped_initial_is_retained_without_branch_calls(dataset, tmp_path):
    class NeverFinalProvider:
        def __init__(self):
            self.calls = 0

        def complete(self, messages, **kwargs):
            request = {
                "kind": "tool",
                "request": {
                    "operation": "read_document",
                    "start": self.calls,
                    "length": 1,
                },
            }
            self.calls += 1
            return Completion(
                json.dumps(request),
                "fake",
                "id",
                "stop",
                {"prompt_tokens": 10, "completion_tokens": 5},
            )

    write_split(tmp_path, "data", dataset)
    provider = NeverFinalProvider()
    compare_adjudication(
        tmp_path / "data/inputs.jsonl",
        tmp_path / "run",
        provider=provider,
        public_provider={"model": "fake"},
        config=RunConfig(concurrency=1),
        settings=AdjudicationConfig(),
        cases=1,
        versions=("v3",),
    )
    report = analyze_paired(tmp_path / "data", tmp_path / "run", tmp_path / "analysis")
    assert provider.calls == report["actual_model_calls"] == 8
    for mode in ("self", "reviewer"):
        transition = report["results"][mode]["transitions"][0]
        assert not transition["initial_reviewable"]
        assert transition["stage_outcomes"] == [] and transition["new_calls"] == 0
        assert transition["final"]["reason"] == "FINAL_ACTION_REQUIRED"
        assert report["results"][mode]["summary"]["metrics"]["cases"] == 1
