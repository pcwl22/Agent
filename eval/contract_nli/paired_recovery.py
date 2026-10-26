"""Verify materialized initial recovery against immutable component records."""

from pathlib import Path

from app.verification.baseline import digest, read_inputs
from app.verification.resume_comparison import read_json, read_lines


def validate_initial_recovery(experiment, receipt):
    recovery = experiment / "recovery"
    plan = read_json(recovery / "plan.json")
    if digest(recovery / "plan.json") != receipt["recovery_plan_sha256"]:
        raise ValueError("recovery plan changed")
    source = Path(plan["source"])
    if any(digest(source / name) != sha for name, sha in plan["source_hashes"].items()):
        raise ValueError("original interrupted source changed")
    old_path = recovery / "original-interrupted"
    for name, sha in plan["source_hashes"].items():
        if (
            name.startswith("initial/")
            and digest(old_path / name.removeprefix("initial/")) != sha
        ):
            raise ValueError("archived interrupted component changed")
    initial = experiment / "initial"
    manifest = read_json(initial / "manifest.json")
    supplement = recovery / "supplement"
    new_manifest = read_json(supplement / "manifest.json")
    lineage = manifest.get("recovery", {})
    if (
        lineage.get("plan_sha256") != digest(recovery / "plan.json")
        or lineage.get("original_manifest_sha256") != digest(old_path / "manifest.json")
        or lineage.get("supplement_manifest_sha256")
        != digest(supplement / "manifest.json")
        or new_manifest["status"] != "finished"
        or new_manifest["config"] != plan["remaining_global_budget"]
        or new_manifest["provider"] != manifest["provider"]
        or new_manifest["execution_profile"] != manifest["execution_profile"]
        or new_manifest["source_inputs_sha256"]
        != digest(recovery / "pending-inputs.jsonl")
        or plan["unknown_prior_calls"] is not None
        or plan["unknown_prior_usage"] is not None
    ):
        raise ValueError("recovery component provenance differs")
    for name, key in (
        ("events.jsonl", "events_sha256"),
        ("predictions.jsonl", "predictions_sha256"),
        ("inputs.jsonl", "selected_inputs_sha256"),
    ):
        if digest(supplement / name) != new_manifest[key]:
            raise ValueError("recovery supplement artifact changed")
    old_events = read_lines(old_path / "events.jsonl")
    new_events = read_lines(supplement / "events.jsonl")
    tasks = read_inputs(initial / "inputs.jsonl")
    if (
        read_inputs(supplement / "inputs.jsonl") != tasks[len(old_events) :]
        or [e["case_id"] for e in old_events] != plan["reused_case_ids"]
        or [e["case_id"] for e in new_events] != plan["pending_case_ids"]
        or read_lines(initial / "events.jsonl") != old_events + new_events
        or plan["known_prior_calls"] != sum(len(e["attempts"]) for e in old_events)
        or manifest["calls"] != plan["known_prior_calls"] + new_manifest["calls"]
        or new_manifest["calls"] != sum(len(e["attempts"]) for e in new_events)
    ):
        raise ValueError("recovery reused records or call accounting differs")
    return {
        "unknown_prior_calls": None,
        "unknown_prior_usage": None,
        "totals_are_recorded_lower_bounds": True,
        "recovery_plan_sha256": digest(recovery / "plan.json"),
    }
