"""Recover an interrupted v5 initial prefix into a new paired experiment.

Only absent cases are attempted. Frozen runtime sources and all terminal results
are retained; unknown prior work is reserved against the original run ceilings.
"""

import json
import shutil
import time
from collections import Counter
from dataclasses import replace
from functools import partial

from app.verification.adjudication import (
    AdjudicationConfig,
    adjudication_profile,
    execute_adjudicated,
)
from app.verification.baseline import RunConfig, digest, read_inputs, run
from app.verification.bound_adjudication import execute_initial, initial_profile
from app.verification.resume_comparison import (
    read_json,
    read_lines,
    validate_run,
    write_json,
)


def resume_initial(source, inputs, output, *, provider, public_provider):
    if output.exists():
        raise ValueError("choose a new recovery directory")
    protocol = read_json(source / "protocol.json")
    receipt = read_json(source / "experiment.json")
    if (
        receipt["status"] != "running"
        or receipt["runs"]
        or receipt["protocol_sha256"] != digest(source / "protocol.json")
        or protocol["order"] != ["initial", "self", "reviewer"]
        or protocol["provider"] != public_provider
        or protocol["source_inputs_sha256"] != digest(inputs)
        or (source / "self").exists()
        or (source / "reviewer").exists()
    ):
        raise ValueError(
            "only an interrupted initial prefix with unchanged provider/input is supported"
        )
    config = RunConfig(**protocol["config"])
    if config.concurrency != 1:
        raise ValueError("recovery requires sequential execution")
    tasks = [
        t for t in read_inputs(inputs) if t.document_id in protocol["document_ids"]
    ]
    if [t.case_id for t in tasks] != protocol["case_ids"]:
        raise ValueError("whole-document cohort differs")
    # This recovery supports the frozen default role budgets only. Reconstructing
    # JSON through numeric coercion (240 -> 240.0) would change prompt profile hashes.
    settings = AdjudicationConfig()
    profiles = protocol["profiles"]
    initial = initial_profile(settings.initial)
    version = profiles["self"]["prompt_version"].rsplit("-", 1)[-1]
    if (
        version not in {"v5", "v5.1"}
        or profiles["initial"] != initial
        or any(
            adjudication_profile(m, settings, version, initial) != profiles[m]
            for m in ("self", "reviewer")
        )
    ):
        raise ValueError("frozen profile differs from runtime")
    old_manifest, old_events = validate_run(
        source / "initial", protocol, tasks, partial_run=True
    )
    pending = tasks[len(old_events) :]
    if not pending:
        raise ValueError("all cases are present; no inference recovery is needed")
    known_calls = sum(len(e["attempts"]) for e in old_events)
    known_tokens = sum(
        a["input_token_estimate"] + config.max_output_tokens
        for e in old_events
        for a in e["attempts"]
    )
    known_seconds = sum(e["duration_ms"] for e in old_events) / 1000
    bounds = settings.initial
    unknown = {
        "cases": len(pending),
        "calls": len(pending) * bounds.max_model_calls,
        "tokens": len(pending) * bounds.max_reserved_tokens,
        "seconds": len(pending) * bounds.max_seconds,
    }
    remaining = replace(
        config,
        max_calls=config.max_calls - known_calls - unknown["calls"],
        max_reserved_tokens=config.max_reserved_tokens
        - known_tokens
        - unknown["tokens"],
        max_seconds=config.max_seconds - known_seconds - unknown["seconds"],
    )
    remaining.validate()
    hashes = {
        p.relative_to(source).as_posix(): digest(p)
        for p in source.rglob("*")
        if p.is_file()
    }
    output.mkdir(parents=True)
    shutil.copy2(source / "protocol.json", output / "protocol.json")
    recovery = output / "recovery"
    recovery.mkdir()
    plan = {
        "schema_version": "paired-initial-recovery/v1",
        "source": str(source.resolve()),
        "source_hashes": hashes,
        "reused_case_ids": [e["case_id"] for e in old_events],
        "pending_case_ids": [t.case_id for t in pending],
        "known_prior_calls": known_calls,
        "unknown_prior_calls": None,
        "unknown_prior_usage": None,
        "unknown_case_allowance_reserved": unknown,
        "remaining_global_budget": remaining.__dict__,
        "policy": "reuse every terminal case including failure/review; only absent cases are retried; no gold access; counters are recorded lower bounds",
    }
    write_json(recovery / "plan.json", plan)
    shutil.copytree(source / "initial", recovery / "original-interrupted")
    pending_path = recovery / "pending-inputs.jsonl"
    pending_path.write_text(
        "".join(t.model_dump_json() + "\n" for t in pending),
        encoding="utf-8",
        newline="\n",
    )
    receipt = {
        "protocol_sha256": digest(output / "protocol.json"),
        "status": "running",
        "runs": [],
        "recovery_plan_sha256": digest(recovery / "plan.json"),
    }
    write_json(output / "experiment.json", receipt)
    supplement = run(
        pending_path,
        recovery / "supplement",
        provider=provider,
        public_provider=public_provider,
        config=remaining,
        task_executor=partial(execute_initial, settings=settings.initial),
        execution_profile=initial,
    )
    if any(digest(source / p) != h for p, h in hashes.items()):
        raise ValueError("interrupted source changed during recovery")
    events = old_events + read_lines(recovery / "supplement/events.jsonl")
    if [e["case_id"] for e in events] != protocol["case_ids"]:
        raise ValueError("recovered cohort differs")
    target = output / "initial"
    shutil.copytree(source / "initial", target)
    for name, rows in (
        ("events.jsonl", events),
        ("predictions.jsonl", [e["decision"] for e in events]),
    ):
        (target / name).write_text(
            "".join(json.dumps(e, ensure_ascii=False) + "\n" for e in rows),
            encoding="utf-8",
            newline="\n",
        )
    statuses = Counter(e["decision"]["status"] for e in events)
    manifest = {
        **old_manifest,
        "status": "finished",
        "finished_at": supplement["finished_at"],
        "calls": known_calls + supplement["calls"],
        "reserved_tokens": known_tokens + supplement["reserved_tokens"],
        "duration_seconds": round(known_seconds + supplement["duration_seconds"], 2),
        "events_sha256": digest(target / "events.jsonl"),
        "predictions_sha256": digest(target / "predictions.jsonl"),
        "status_counts": dict(statuses),
        "rate_limit_events": supplement["rate_limit_events"],
        "abort_code": supplement["abort_code"],
        "outcome": "complete"
        if statuses["completed"] == len(tasks)
        else "degraded"
        if statuses["completed"]
        else "failed",
        "recovery": {
            "plan_sha256": digest(recovery / "plan.json"),
            "original_manifest_sha256": digest(source / "initial/manifest.json"),
            "supplement_manifest_sha256": digest(recovery / "supplement/manifest.json"),
            "unknown_prior_calls": None,
            "unknown_prior_usage": None,
            "accounting": "recorded lower bounds, interrupted in-flight work unknown; offline gap excluded",
        },
    }
    write_json(target / "manifest.json", manifest)
    cache = {e["case_id"]: e for e in events}
    for mode in protocol["order"]:
        if mode != "initial":
            time.sleep(config.min_request_interval)

            def executor(task, provider, config, budget, mode=mode):
                return execute_adjudicated(
                    task,
                    provider,
                    config,
                    budget,
                    settings=settings,
                    mode=mode,
                    initial=cache[task.case_id],
                    version=version,
                )

            manifest = run(
                inputs,
                output / mode,
                provider=provider,
                public_provider=public_provider,
                config=config,
                document_ids=tuple(protocol["document_ids"]),
                task_executor=executor,
                execution_profile=profiles[mode],
            )
        receipt["runs"].append(
            {
                "mode": mode,
                "cases": manifest["cases"],
                "calls": manifest["calls"],
                "outcome": manifest["outcome"],
                "abort_code": manifest["abort_code"],
                "manifest_sha256": digest(output / mode / "manifest.json"),
            }
        )
        write_json(output / "experiment.json", receipt)
        print(json.dumps(receipt["runs"][-1]), flush=True)
        if manifest["abort_code"]:
            receipt["status"] = "stopped"
            break
    else:
        receipt["status"] = "finished"
    receipt["unrun_modes"] = [
        m for m in protocol["order"] if m not in {r["mode"] for r in receipt["runs"]}
    ]
    write_json(output / "experiment.json", receipt)
    return receipt
