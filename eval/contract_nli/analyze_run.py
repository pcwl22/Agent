"""Independent scoring and error inventory for a finished baseline run."""

from __future__ import annotations

import argparse
import json
import math
import statistics
from collections import Counter
from pathlib import Path

from app.verification.models import GoldLabel, VerificationInput
from eval.contract_nli.dataset import sha256_file
from eval.contract_nli.prepare import write_json
from eval.contract_nli.score import read_jsonl
from eval.contract_nli.scoring import score_predictions


def analyze(dataset: Path, run_dir: Path, output: Path) -> dict:
    if output.exists():
        raise ValueError("analysis output exists; choose a new directory")
    source = json.loads((dataset / "manifest.json").read_text(encoding="utf-8"))
    manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
    if manifest.get("status") != "finished":
        raise ValueError("run has not finished")
    for name, key in (("inputs.jsonl", "inputs_sha256"), ("gold.jsonl", "gold_sha256")):
        if sha256_file(dataset / name) != source[key]:
            raise ValueError("prepared dataset hash mismatch")
    if manifest["source_inputs_sha256"] != source["inputs_sha256"]:
        raise ValueError("run was not produced from this input split")
    for name, key in (
        ("inputs.jsonl", "selected_inputs_sha256"),
        ("predictions.jsonl", "predictions_sha256"),
        ("events.jsonl", "events_sha256"),
    ):
        if sha256_file(run_dir / name) != manifest[key]:
            raise ValueError("run artifact hash mismatch")
    tasks = [
        VerificationInput.model_validate(row)
        for row in read_jsonl(run_dir / "inputs.jsonl")
    ]
    original = {
        row["case_id"]: VerificationInput.model_validate(row)
        for row in read_jsonl(dataset / "inputs.jsonl")
    }
    if any(original.get(task.case_id) != task for task in tasks):
        raise ValueError("selected task differs from prepared input")
    selected = {task.case_id for task in tasks}
    gold = [
        GoldLabel.model_validate(row)
        for row in read_jsonl(dataset / "gold.jsonl")
        if row["case_id"] in selected
    ]
    if any(answer.split != source["split"] for answer in gold):
        raise ValueError("gold split differs from dataset manifest")
    predictions = read_jsonl(run_dir / "predictions.jsonl")
    report = score_predictions(tasks, gold, predictions)
    events = read_jsonl(run_dir / "events.jsonl")
    event_ids = [item["case_id"] for item in events]
    if len(set(event_ids)) != len(event_ids) or set(event_ids) != selected:
        raise ValueError("events and selected cases differ")
    prediction_map = {row["case_id"]: row for row in predictions}
    if any(event["decision"] != prediction_map[event["case_id"]] for event in events):
        raise ValueError("event decisions and predictions differ")
    attempts = [attempt for event in events for attempt in event["attempts"]]
    known_usage = [
        attempt["usage"]
        for attempt in attempts
        if isinstance(attempt.get("usage"), dict)
        and all(
            type(attempt["usage"].get(key)) is int and attempt["usage"][key] >= 0
            for key in ("prompt_tokens", "completion_tokens")
        )
    ]
    durations = [
        event["duration_ms"]
        for event in events
        if isinstance(event.get("duration_ms"), (float, int))
    ]
    models = Counter(
        attempt["response_model"]
        for attempt in attempts
        if attempt.get("response_model")
    )
    usage = {
        "attempts": len(attempts),
        "known_usage_attempts": len(known_usage),
        "unknown_usage_attempts": len(attempts) - len(known_usage),
        "reported_prompt_tokens": sum(item["prompt_tokens"] for item in known_usage)
        if known_usage
        else None,
        "reported_completion_tokens": sum(
            item["completion_tokens"] for item in known_usage
        )
        if known_usage
        else None,
    }
    runtime = {
        "wall_seconds": manifest["duration_seconds"],
        "response_models": dict(models),
        "case_latency_p50_ms": statistics.median(durations) if durations else None,
        "case_latency_p95_ms": sorted(durations)[math.ceil(0.95 * len(durations)) - 1]
        if durations
        else None,
        "latency_scope": "case execution including retries, excludes executor queue time",
        "usage": usage,
        "cost": None,
        "cost_note": manifest["cost_note"],
    }
    if manifest.get("recovery"):
        runtime["recovery_accounting"] = manifest["recovery"]
        runtime["usage"]["unrecorded_prior_attempts"] = None
        runtime["usage"]["totals_are_recorded_lower_bounds"] = True
    by_id = {task.case_id: task for task in tasks}
    by_event = {event["case_id"]: event for event in events}
    error_counts = Counter()
    errors = []
    for row in report["cases"]:
        categories = []
        if row["status"] != "completed":
            categories.append("not_completed")
        elif not row["label_correct"]:
            categories.append("label_error")
        if row["status"] == "completed" and row["evidence"]:
            if row["evidence"]["fn"]:
                categories.append("evidence_missing")
            if row["evidence"]["fp"]:
                categories.append("evidence_extra")
        error_counts.update(categories)
        if categories:
            task = by_id[row["case_id"]]
            spans = {
                span.span_id: task.text[span.start : span.end] for span in task.spans
            }
            errors.append(
                {
                    **row,
                    "categories": categories,
                    "hypothesis": task.hypothesis,
                    "source_url": task.source_url,
                    "model_reason": by_event[row["case_id"]]["decision"].get("reason"),
                    "gold_evidence": {
                        str(i): spans[i] for i in row["gold_evidence_span_ids"]
                    },
                    "predicted_evidence": {
                        str(i): spans[i] for i in row["predicted_evidence_span_ids"]
                    },
                }
            )
    report["runtime"] = runtime
    report["provenance"] = {
        "run_manifest_sha256": sha256_file(run_dir / "manifest.json"),
        "dataset_manifest_sha256": sha256_file(dataset / "manifest.json"),
        "split": source["split"],
        "prompt_version": manifest["prompt_version"],
        "analysis_sources": {
            path.name: sha256_file(path)
            for path in (Path(__file__), Path(__file__).with_name("scoring.py"))
        },
    }
    output.mkdir(parents=True)
    write_json(output / "score.json", report)
    write_json(output / "errors.json", errors)
    summary = {
        "model_quality_evaluation_available": report["metrics"]["completed"] > 0,
        "metrics": report["metrics"],
        "runtime": runtime,
        "error_categories": dict(error_counts),
        "provenance": report["provenance"],
        "note": "Development baseline; automatic error categories are symptoms, not semantic diagnoses. When no decisions completed, scores describe execution failure, not model quality.",
    }
    write_json(output / "summary.json", summary)
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, required=True)
    parser.add_argument("--run", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(analyze(args.dataset, args.run, args.output), indent=2))


if __name__ == "__main__":
    main()
