"""Verify the cross-model envelope, then independently replay and score each model."""

import argparse
import json
from pathlib import Path

from app.verification.baseline import digest
from eval.contract_nli.analyze_adjudication import analyze_paired
from eval.contract_nli.prepare import write_json


def analyze_models(dataset, experiment, output):
    if output.exists():
        raise ValueError("choose a new analysis directory")
    protocol = json.loads((experiment / "protocol.json").read_text(encoding="utf-8"))
    record = json.loads((experiment / "experiment.json").read_text(encoding="utf-8"))
    if (
        record["status"] not in {"finished", "stopped"}
        or digest(experiment / "protocol.json") != record["protocol_sha256"]
    ):
        raise ValueError("unfinished comparison or protocol changed")
    if digest(dataset / "inputs.jsonl") != protocol["inputs_sha256"]:
        raise ValueError("source inputs differ")
    count = len(record["runs"])
    if [
        {"model": r["model"], "directory": r["directory"]} for r in record["runs"]
    ] != protocol["order"][:count] or record["unrun_models"] != [
        p["requested_model"] for p in protocol["participants"][count:]
    ]:
        raise ValueError("model order/coverage differs")
    if record["status"] == "finished" and record["unrun_models"]:
        raise ValueError("finished experiment skipped models")
    if any(r["status"] != "finished" for r in record["runs"][:-1]) or (
        record["runs"] and record["runs"][-1]["status"] != record["status"]
    ):
        raise ValueError("model stop status differs from outer experiment")
    results = {}
    for entry, participant in zip(
        record["runs"], protocol["participants"], strict=False
    ):
        directory = entry["directory"]
        run = experiment / directory
        nested = json.loads((run / "protocol.json").read_text(encoding="utf-8"))
        if digest(run / "experiment.json") != entry["experiment_sha256"]:
            raise ValueError("model experiment changed")
        child_record = json.loads((run / "experiment.json").read_text(encoding="utf-8"))
        if child_record["status"] != entry["status"]:
            raise ValueError("model stop status differs")
        for name, expected in {
            "source_inputs_sha256": protocol["inputs_sha256"],
            "case_ids": protocol["case_ids"],
            "profiles": protocol["profiles"],
            "config": protocol["config"],
            "provider": participant,
            "inference_sources": protocol["inference_sources"],
        }.items():
            if nested[name] != expected:
                raise ValueError("model differs from common frozen protocol")
        analysis = analyze_paired(dataset, run, output / directory)
        if analysis["actual_model_calls"] != entry["actual_model_calls"]:
            raise ValueError("model call accounting differs")
        results[participant["requested_model"]] = analysis
    output.mkdir(parents=True, exist_ok=True)
    summary = {
        "schema_version": "cross-model-analysis/v1",
        "protocol_sha256": record["protocol_sha256"],
        "experiment_sha256": digest(experiment / "experiment.json"),
        "analysis_source_sha256": digest(Path(__file__)),
        "case_ids": protocol["case_ids"],
        "unrun_models": record["unrun_models"],
        "actual_model_calls": sum(r["actual_model_calls"] for r in results.values()),
        "results": results,
        "limitations": protocol["limitations"],
    }
    write_json(output / "summary.json", summary)
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, required=True)
    parser.add_argument("--experiment", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = analyze_models(args.dataset, args.experiment, args.output)
    print(
        json.dumps(
            {
                "models": list(result["results"]),
                "actual_model_calls": result["actual_model_calls"],
                "unrun_models": result["unrun_models"],
            }
        )
    )
