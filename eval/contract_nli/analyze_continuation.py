"""Score the declared remaining repeats without calling an interrupted plan complete."""

from pathlib import Path

from app.verification.baseline import digest
from app.verification.resume_comparison import read_json, read_lines, write_json
from eval.contract_nli.analyze_adjudication import analyze_paired
from eval.contract_nli.analyze_repeated import aggregate_repeats


def analyze_continuation(dataset, experiment, output):
    if output.exists():
        raise ValueError("choose a new analysis directory")
    plan = read_json(experiment / "plan.json")
    record = read_json(experiment / "experiment.json")
    continuation = read_json(experiment / "continuation.json")
    order = continuation["remaining_repeats"]
    runs = record["runs"]
    if (
        digest(experiment / "plan.json") != record["plan_sha256"]
        or digest(experiment / "continuation.json") != record["continuation_sha256"]
        or continuation["original_plan_sha256"] != record["plan_sha256"]
        or digest(dataset / "inputs.jsonl") != plan["inputs_sha256"]
        or continuation["archived_repeats"] != ["repeat-1"]
        or order != plan["order"][1:]
        or plan["order"] != ["repeat-1", "repeat-2", "repeat-3"]
        or plan["repeats"] != 3
        or record["status"] not in {"finished", "stopped"}
        or not runs
        or [r["repeat"] for r in runs] != order[: len(runs)]
        or record["unrun_repeats"] != order[len(runs) :]
        or (record["status"] == "finished" and record["unrun_repeats"])
        or any(r["status"] != "finished" for r in runs[:-1])
        or runs[-1]["status"] != record["status"]
    ):
        raise ValueError("continuation identity/order/status differs")
    source = Path(continuation["source"])
    if any(
        digest(source / name) != sha
        for name, sha in continuation["source_hashes"].items()
    ):
        raise ValueError("archived interrupted source changed")
    archived = {
        mode: read_lines(source / "repeat-1" / mode / "events.jsonl")
        for mode in ("initial", "self", "reviewer")
    }
    if {mode: len(rows) for mode, rows in archived.items()} != continuation[
        "first_repeat_counts"
    ] or sum(
        len(e["attempts"]) for rows in archived.values() for e in rows
    ) != continuation["archived_known_model_calls_lower_bound"]:
        raise ValueError("archived call accounting differs")
    results = {}
    for entry in runs:
        directory = experiment / entry["repeat"]
        protocol = read_json(directory / "protocol.json")
        child = read_json(directory / "experiment.json")
        if (
            digest(directory / "experiment.json") != entry["experiment_sha256"]
            or child["status"] != entry["status"]
        ):
            raise ValueError("repeat receipt differs")
        for key in (
            "profiles",
            "config",
            "provider",
            "inference_sources",
            "case_ids",
            "document_ids",
        ):
            if protocol[key] != plan[key]:
                raise ValueError("repeat differs from frozen plan")
        if protocol["source_inputs_sha256"] != plan["inputs_sha256"]:
            raise ValueError("repeat input differs")
        result = analyze_paired(dataset, directory, output / entry["repeat"])
        if result["actual_model_calls"] != entry["actual_model_calls"]:
            raise ValueError("repeat call accounting differs")
        results[entry["repeat"]] = result
    calls = sum(r["actual_model_calls"] for r in results.values())
    finished = [r["repeat"] for r in runs if r["status"] == "finished"]
    summary = {
        "schema_version": "interrupted-repeat-tail-analysis/v1",
        "plan_sha256": record["plan_sha256"],
        "continuation_sha256": record["continuation_sha256"],
        "experiment_sha256": digest(experiment / "experiment.json"),
        "analysis_source_sha256": digest(Path(__file__)),
        "unique_cases": len(plan["case_ids"]),
        "document_ids": plan["document_ids"],
        "original_planned_repeats": plan["repeats"],
        "original_plan_fully_completed": False,
        "archived_repeats": continuation["archived_repeats"],
        "finished_repeats": finished,
        "incomplete_repeats": [r["repeat"] for r in runs if r["status"] != "finished"],
        "unrun_repeats": record["unrun_repeats"],
        "results": results,
        "aggregate": aggregate_repeats({name: results[name] for name in finished}),
        "aggregate_scope": "Complete paired repeats only; stopped runs remain diagnostic results.",
        "actual_model_calls": calls,
        "archived_recorded_calls_lower_bound": continuation[
            "archived_known_model_calls_lower_bound"
        ],
        "project_recorded_calls_lower_bound": calls
        + continuation["archived_known_model_calls_lower_bound"],
        "unknown_prior_calls": None,
        "unknown_prior_usage": None,
        "limitations": [plan["limitations"], continuation["limitations"]],
    }
    write_json(output / "summary.json", summary)
    return summary
