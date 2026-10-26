"""Audit frozen repeated paired runs; summarize repeats without inflating sample size."""

import argparse
import json
from pathlib import Path
from statistics import mean

from app.verification.baseline import digest
from eval.contract_nli.analyze_adjudication import analyze_paired
from eval.contract_nli.prepare import write_json


def aggregate_repeats(results):
    aggregate = {}
    modes = list(dict.fromkeys(m for r in results.values() for m in r["results"]))
    for mode in modes:
        rows = [r["results"][mode] for r in results.values() if mode in r["results"]]
        metrics = [r["summary"]["metrics"] for r in rows]
        entry = {"observed_repeats": len(rows), "metrics": {}}
        for key in ("macro_f1", "accuracy", "coverage", "joint_exact_accuracy"):
            values = [m[key] for m in metrics]
            entry["metrics"][key] = {
                "values": values,
                "mean": mean(values),
                "min": min(values),
                "max": max(values),
            }
        entry["case_executions"] = sum(m["cases"] for m in metrics)
        entry["usage"] = {
            key: (
                sum(values)
                if (
                    values := [
                        r["summary"]["runtime"]["usage"][key]
                        for r in rows
                        if r["summary"]["runtime"]["usage"][key] is not None
                    ]
                )
                else None
            )
            for key in (
                "attempts",
                "known_usage_attempts",
                "unknown_usage_attempts",
                "reported_prompt_tokens",
                "reported_completion_tokens",
            )
        }
        entry["usage_note"] = (
            "Token sums cover known usage only; all-unknown stays null, and unknown attempt counts remain separate."
        )
        entry["revision_counts"] = {
            key: sum(r["revision_metrics"]["counts"][key] for r in rows)
            for key in rows[0].get("revision_metrics", {}).get("counts", {})
        }
        aggregate[mode] = entry
    return aggregate


def analyze_repeated(dataset, experiment, output):
    if output.exists():
        raise ValueError("choose a new analysis directory")
    plan = json.loads((experiment / "plan.json").read_text(encoding="utf-8"))
    record = json.loads((experiment / "experiment.json").read_text(encoding="utf-8"))
    order = plan["order"]
    runs = record["runs"]
    if (
        record["status"] not in {"finished", "stopped"}
        or record["plan_sha256"] != digest(experiment / "plan.json")
        or plan["inputs_sha256"] != digest(dataset / "inputs.jsonl")
        or len(order) != plan["repeats"]
        or order != [f"repeat-{i}" for i in range(1, len(order) + 1)]
        or not order
        or not runs
        or [r["repeat"] for r in runs] != order[: len(runs)]
        or record["unrun_repeats"] != order[len(runs) :]
        or (record["status"] == "finished" and record["unrun_repeats"])
        or any(r["status"] != "finished" for r in runs[:-1])
        or runs[-1]["status"] != record["status"]
    ):
        raise ValueError("repeated experiment plan/status/order differs")
    results = {}
    for entry in runs:
        directory = experiment / entry["repeat"]
        child = json.loads((directory / "experiment.json").read_text(encoding="utf-8"))
        protocol = json.loads((directory / "protocol.json").read_text(encoding="utf-8"))
        if (
            digest(directory / "experiment.json") != entry["experiment_sha256"]
            or child["status"] != entry["status"]
        ):
            raise ValueError("repeat result/status changed")
        for key, expected in {
            "source_inputs_sha256": plan["inputs_sha256"],
            "document_ids": plan["document_ids"],
            "case_ids": plan["case_ids"],
            "profiles": plan["profiles"],
            "config": plan["config"],
            "provider": plan["provider"],
            "inference_sources": plan["inference_sources"],
        }.items():
            if protocol[key] != expected:
                raise ValueError("repeat differs from frozen plan")
        result = analyze_paired(dataset, directory, output / entry["repeat"])
        if result["actual_model_calls"] != entry["actual_model_calls"]:
            raise ValueError("repeat call accounting differs")
        results[entry["repeat"]] = result
    summary = {
        "schema_version": "repeated-paired-analysis/v1",
        "plan_sha256": record["plan_sha256"],
        "experiment_sha256": digest(experiment / "experiment.json"),
        "analysis_source_sha256": digest(Path(__file__)),
        "unique_cases": len(plan["case_ids"]),
        "document_ids": plan["document_ids"],
        "planned_repeats": plan["repeats"],
        "unrun_repeats": record["unrun_repeats"],
        "results": results,
        "aggregate": aggregate_repeats(results),
        "actual_model_calls": sum(r["actual_model_calls"] for r in results.values()),
        "limitations": plan["limitations"],
    }
    recovered = {
        name: row["recovery_accounting"]
        for name, row in results.items()
        if row.get("recovery_accounting")
    }
    if recovered:
        summary["recovery_accounting"] = {
            "repeats": recovered,
            "totals_are_recorded_lower_bounds": True,
            "unknown_prior_calls": None,
            "unknown_prior_usage": None,
        }
    write_json(output / "summary.json", summary)
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, required=True)
    parser.add_argument("--experiment", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = analyze_repeated(args.dataset, args.experiment, args.output)
    print(
        json.dumps(
            {
                k: result[k]
                for k in (
                    "unique_cases",
                    "planned_repeats",
                    "unrun_repeats",
                    "actual_model_calls",
                    "aggregate",
                )
            }
        )
    )
