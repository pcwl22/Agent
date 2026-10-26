"""Whole-cohort scoring; abstentions and missing outputs never disappear."""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable
from typing import Any

from pydantic import ValidationError

from app.verification.models import (
    LABELS,
    GoldLabel,
    VerificationDecision,
    VerificationInput,
)


def _ratio(numerator: int, denominator: int) -> float:
    return numerator / denominator if denominator else 0.0


def _prf(tp: int, fp: int, fn: int) -> dict[str, float | int]:
    return {
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "precision": _ratio(tp, tp + fp),
        "recall": _ratio(tp, tp + fn),
        "f1": _ratio(2 * tp, 2 * tp + fp + fn),
    }


def _unique(records: Iterable[Any], kind: str) -> dict[str, Any]:
    result = {}
    for record in records:
        if record.case_id in result:
            raise ValueError(f"duplicate {kind} case ID: {record.case_id}")
        result[record.case_id] = record
    return result


def score_predictions(
    inputs: Iterable[VerificationInput],
    gold: Iterable[GoldLabel],
    predictions: Iterable[dict[str, Any]],
) -> dict[str, Any]:
    tasks = _unique(inputs, "input")
    answers = _unique(gold, "gold")
    if not tasks or tasks.keys() != answers.keys():
        raise ValueError("input and gold case sets must be nonempty and identical")
    for case_id, answer in answers.items():
        task = tasks[case_id]
        if (task.document_id, task.hypothesis_id) != (
            answer.document_id,
            answer.hypothesis_id,
        ):
            raise ValueError("gold document/hypothesis identity differs from input")
        if not set(answer.evidence_span_ids) <= {s.span_id for s in task.spans}:
            raise ValueError("gold cites unknown spans")
    raw_predictions = {}
    for raw in predictions:
        if not isinstance(raw, dict) or not isinstance(raw.get("case_id"), str):
            raise TypeError("prediction must identify its case")
        case_id = raw["case_id"]
        if case_id not in tasks or case_id in raw_predictions:
            raise ValueError("unknown or duplicate prediction case ID")
        raw_predictions[case_id] = raw

    confusion = {
        label: {pred: 0 for pred in (*LABELS, "NoDecision")} for label in LABELS
    }
    status_counts: Counter[str] = Counter()
    rows = []
    evidence_tp = evidence_fp = evidence_fn = evidence_exact = evidence_cases = 0
    completed = correct = joint_correct = 0
    for case_id, task in tasks.items():
        answer = answers[case_id]
        raw = raw_predictions.get(case_id)
        decision = None
        error = ""
        status = "missing"
        if raw is not None:
            try:
                decision = VerificationDecision.model_validate(raw)
                decision.check_input(task)
                status = decision.status
            except (ValidationError, ValueError):
                status, decision, error = "invalid", None, "INVALID_DECISION"
        status_counts[status] += 1
        predicted_label = decision.label if decision and status == "completed" else None
        predicted_spans = set(decision.evidence_span_ids) if predicted_label else set()
        gold_spans = set(answer.evidence_span_ids)
        label_correct = predicted_label == answer.label
        confusion[answer.label][predicted_label or "NoDecision"] += 1
        if status == "completed":
            completed += 1
        correct += int(label_correct)
        # Evidence metrics only on gold-supported/contradicted cases, independently of label correctness.
        evidence = None
        if answer.label != "NotMentioned":
            tp = len(predicted_spans & gold_spans)
            fp = len(predicted_spans - gold_spans)
            fn = len(gold_spans - predicted_spans)
            evidence_tp += tp
            evidence_fp += fp
            evidence_fn += fn
            evidence_cases += 1
            evidence_exact += int(predicted_spans == gold_spans)
            evidence = _prf(tp, fp, fn)
        joint = label_correct and predicted_spans == gold_spans
        joint_correct += int(joint)
        rows.append(
            {
                "case_id": case_id,
                "document_id": task.document_id,
                "status": status,
                "error_code": error,
                "gold_label": answer.label,
                "predicted_label": predicted_label,
                "label_correct": label_correct,
                "gold_evidence_span_ids": sorted(gold_spans),
                "predicted_evidence_span_ids": sorted(predicted_spans),
                "evidence": evidence,
                "joint_exact": joint,
            }
        )
    by_class = {}
    for label in LABELS:
        tp = confusion[label][label]
        fp = sum(confusion[other][label] for other in LABELS if other != label)
        fn = sum(confusion[label].values()) - tp
        by_class[label] = {
            **_prf(tp, fp, fn),
            "support": sum(confusion[label].values()),
        }
    total = len(tasks)
    per_document: dict[str, list[bool]] = {}
    for row in rows:
        per_document.setdefault(row["document_id"], []).append(row["label_correct"])
    return {
        "schema_version": "contract-verification-score/v1",
        "metrics": {
            "cases": total,
            "documents": len(per_document),
            "completed": completed,
            "coverage": _ratio(completed, total),
            "accuracy": _ratio(correct, total),
            "selective_accuracy": _ratio(correct, completed) if completed else None,
            "macro_f1": sum(float(row["f1"]) for row in by_class.values())
            / len(LABELS),
            "document_macro_accuracy": sum(
                sum(values) / len(values) for values in per_document.values()
            )
            / len(per_document),
            "joint_exact_accuracy": _ratio(joint_correct, total),
            "status_counts": dict(sorted(status_counts.items())),
            "by_class": by_class,
            "confusion_matrix": confusion,
            "evidence": {
                "eligible_cases": evidence_cases,
                "unit": "official_span_id",
                **_prf(evidence_tp, evidence_fp, evidence_fn),
                "exact_match": _ratio(evidence_exact, evidence_cases)
                if evidence_cases
                else None,
            },
        },
        "cases": rows,
    }
