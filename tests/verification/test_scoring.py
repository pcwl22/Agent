import json

import pytest

from app.verification.models import VerificationDecision
from eval.contract_nli.prepare import write_split
from eval.contract_nli.score import score_files
from eval.contract_nli.scoring import score_predictions


def perfect(dataset):
    # Oracle is a scorer test ONLY, never a model baseline or an accuracy claim.
    return [
        {
            "case_id": g.case_id,
            "status": "completed",
            "label": g.label,
            "evidence_span_ids": list(g.evidence_span_ids),
        }
        for g in dataset.gold
    ]


def test_perfect_predictions_score_one(dataset):
    report = score_predictions(dataset.inputs, dataset.gold, perfect(dataset))
    metrics = report["metrics"]
    assert (
        metrics["macro_f1"]
        == metrics["accuracy"]
        == metrics["joint_exact_accuracy"]
        == 1
    )
    assert metrics["evidence"]["f1"] == metrics["coverage"] == 1
    assert metrics["evidence"]["eligible_cases"] == 2


def test_missing_and_abstained_are_false_negatives_not_neutral(dataset):
    prediction = {
        "case_id": dataset.inputs[2].case_id,
        "status": "abstained",
        "reason": "budget exhausted",
    }
    metrics = score_predictions(dataset.inputs, dataset.gold, [prediction])["metrics"]
    assert metrics["accuracy"] == metrics["macro_f1"] == metrics["coverage"] == 0
    assert metrics["selective_accuracy"] is None
    assert metrics["status_counts"] == {"abstained": 1, "missing": 2}
    assert metrics["by_class"]["NotMentioned"]["fn"] == 1
    assert metrics["evidence"]["fn"] == 2


def test_known_confusion_matrix_and_macro_f1(dataset):
    predictions = perfect(dataset)
    predictions[1]["label"] = "Entailment"
    metrics = score_predictions(dataset.inputs, dataset.gold, predictions)["metrics"]
    # E: TP=1 FP=1 FN=0 -> 2/3; C: 0; N: 1 -> macro 5/9.
    assert metrics["macro_f1"] == pytest.approx(5 / 9)
    assert metrics["accuracy"] == pytest.approx(2 / 3)
    assert (
        metrics["evidence"]["f1"] == 1
    )  # Evidence-only score is deliberately independent.
    assert metrics["joint_exact_accuracy"] == pytest.approx(2 / 3)


def test_extra_and_missing_evidence_penalized(dataset):
    predictions = perfect(dataset)
    predictions[0]["evidence_span_ids"] = [
        0,
        1,
    ]  # one true positive, one false positive
    predictions[1]["evidence_span_ids"] = [0]  # one false positive, one false negative
    metrics = score_predictions(dataset.inputs, dataset.gold, predictions)["metrics"]
    assert metrics["evidence"]["tp"] == 1
    assert metrics["evidence"]["fp"] == 2
    assert metrics["evidence"]["fn"] == 1
    assert metrics["evidence"]["f1"] == pytest.approx(0.4)
    assert metrics["joint_exact_accuracy"] == pytest.approx(1 / 3)


@pytest.mark.parametrize(
    "replacement",
    [
        {"status": "completed", "label": "Entailment", "evidence_span_ids": [99]},
        {"status": "completed", "label": "Entailment", "evidence_span_ids": [False]},
        {"status": "completed", "label": "Entailment", "evidence_span_ids": ["0"]},
        {"status": "completed", "label": "Entailment", "evidence_span_ids": []},
        {"status": "completed", "label": "NotMentioned", "evidence_span_ids": [0]},
        {"status": "failed", "label": "NotMentioned", "reason": "timeout"},
        {"status": "completed", "label": "Unsupported"},
        {"status": "completed", "label": "Entailment", "evidence_span_ids": [0, 0]},
        {"status": "needs_review", "reason": " "},
    ],
)
def test_invalid_decisions_never_receive_credit(dataset, replacement):
    predictions = perfect(dataset)
    predictions[0] = {"case_id": dataset.inputs[0].case_id, **replacement}
    metrics = score_predictions(dataset.inputs, dataset.gold, predictions)["metrics"]
    assert metrics["status_counts"] == {"completed": 2, "invalid": 1}
    assert metrics["accuracy"] == pytest.approx(2 / 3)
    assert metrics["coverage"] == pytest.approx(2 / 3)


@pytest.mark.parametrize("status", ["failed", "needs_review", "abstained"])
def test_noncompleted_statuses_are_recorded(dataset, status):
    raw = {
        "case_id": dataset.inputs[0].case_id,
        "status": status,
        "reason": "No decision",
    }
    parsed = VerificationDecision.model_validate(raw)
    assert parsed.label is None
    metrics = score_predictions(dataset.inputs, dataset.gold, [raw])["metrics"]
    assert metrics["status_counts"][status] == 1
    assert metrics["accuracy"] == 0


def test_duplicate_unknown_and_mismatched_cohorts_rejected(dataset):
    predictions = perfect(dataset)
    with pytest.raises(ValueError, match="duplicate"):
        score_predictions(dataset.inputs, dataset.gold, predictions + predictions[:1])
    predictions[0]["case_id"] = "unknown"
    with pytest.raises(ValueError, match="unknown"):
        score_predictions(dataset.inputs, dataset.gold, predictions)
    with pytest.raises(ValueError, match="identical"):
        score_predictions(dataset.inputs, dataset.gold[:-1], [])
    with pytest.raises(ValueError, match="duplicate input"):
        score_predictions(dataset.inputs + dataset.inputs[:1], dataset.gold, [])


def test_score_cli_checks_file_hash_and_does_not_overwrite(tmp_path, dataset):
    write_split(tmp_path, "dev", dataset)
    predictions = tmp_path / "predictions.jsonl"
    predictions.write_text(
        "\n".join(json.dumps(item) for item in perfect(dataset)), encoding="utf-8"
    )
    output = tmp_path / "report.json"
    assert (
        score_files(tmp_path / "dev", predictions, output)["metrics"]["accuracy"] == 1
    )
    with pytest.raises(ValueError, match="already exists"):
        score_files(tmp_path / "dev", predictions, output)
    with (tmp_path / "dev" / "gold.jsonl").open("a") as stream:
        stream.write("\n")
    with pytest.raises(ValueError, match="checksum"):
        score_files(tmp_path / "dev", predictions, tmp_path / "another.json")
