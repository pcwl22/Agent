"""Recover a marked interrupted comparison into a new, auditable directory.

Original artifacts are immutable. Whole terminal cases (including failures and
refusals) are reused, never selected for retry by outcome or evaluator labels.
An interrupted case starts a new attempt; unknown old work is accounted for
separately and conservatively reserved against the original global ceilings.
"""

import argparse
import json
import shutil
import time
from collections import Counter
from dataclasses import replace
from functools import partial
from pathlib import Path

from app.verification.agent import AgentConfig, execute_agent, execution_profile
from app.verification.baseline import ROOT, RunConfig, digest, read_inputs, run
from app.verification.models import VerificationDecision
from app.verification.provider import ChatProvider, ProviderConfig


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path, value):
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def read_lines(path):
    return [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def validate_run(path, protocol, tasks, *, partial_run=False):
    manifest = read_json(path / "manifest.json")
    if manifest.get("recovery"):
        raise ValueError(
            "nested materialized recovery is not supported; preserve its component lineage"
        )
    mode = path.name
    for key in ("provider", "config"):
        if manifest[key] != protocol[key]:
            raise ValueError("run differs from frozen protocol")
    if manifest["execution_profile"] != protocol["profiles"][mode]:
        raise ValueError("profile mismatch")
    if read_inputs(path / "inputs.jsonl") != tasks:
        raise ValueError("input snapshot mismatch")
    if digest(path / "inputs.jsonl") != manifest["selected_inputs_sha256"]:
        raise ValueError("input hash mismatch")
    if manifest["source_inputs_sha256"] != protocol["source_inputs_sha256"]:
        raise ValueError("source split mismatch")
    for relative, expected in manifest["code"]["executed_sources"].items():
        if digest(path / "code" / relative) != expected:
            raise ValueError("source snapshot hash mismatch")
        # No inference-code migration during recovery. New recovery modules are
        # additive; every previously captured runtime source must still match.
        if digest(ROOT / relative) != expected:
            raise ValueError(
                "runtime code changed; use a separately versioned experiment"
            )
    if not partial_run:
        if manifest["status"] != "finished":
            raise ValueError("expected finished source run")
        for name, key in (
            ("events.jsonl", "events_sha256"),
            ("predictions.jsonl", "predictions_sha256"),
        ):
            if digest(path / name) != manifest[key]:
                raise ValueError("finished run hash mismatch")
    elif manifest["status"] != "running":
        raise ValueError("expected interrupted running source run")
    events = read_lines(path / "events.jsonl")
    predictions = read_lines(path / "predictions.jsonl")
    ids = [e["case_id"] for e in events]
    expected_ids = [t.case_id for t in tasks]
    if len(ids) != len(set(ids)) or set(ids) - set(expected_ids):
        raise ValueError("unknown or duplicate event IDs")
    if len(events) != len(predictions) or any(
        e["decision"] != p for e, p in zip(events, predictions, strict=True)
    ):
        raise ValueError("unpaired event/prediction records; manual recovery required")
    if partial_run and ids != expected_ids[: len(ids)]:
        raise ValueError("only a sequential completed prefix can be recovered")
    if not partial_run and set(ids) != set(expected_ids):
        raise ValueError("finished run cohort incomplete")
    by_id = {t.case_id: t for t in tasks}
    for event in events:
        VerificationDecision.model_validate(event["decision"]).check_input(
            by_id[event["case_id"]]
        )
        if any(
            a.get("error_code")
            in {
                "HTTP_429",
                "HTTP_400",
                "HTTP_401",
                "HTTP_402",
                "HTTP_403",
                "HTTP_404",
                "HTTP_422",
            }
            for a in event["attempts"]
        ):
            raise ValueError("provider stop found in source; do not bypass the circuit")
    if manifest.get("abort_code"):
        raise ValueError("source provider circuit is open")
    return manifest, events


def resume(source, inputs, output, *, provider, public_provider):
    if output.exists():
        raise ValueError("recovery output exists; choose a new ID")
    protocol = read_json(source / "protocol.json")
    receipt = read_json(source / "experiment.json")
    if receipt.get("recovery_plan_sha256"):
        raise ValueError("nested recovery is not supported by this version")
    interruption = read_json(source / "interruption.json")
    if interruption["status"] != "interrupted" or receipt["status"] != "running":
        raise ValueError(
            "only an explicitly marked interrupted comparison can be recovered"
        )
    if digest(source / "protocol.json") != receipt["protocol_sha256"]:
        raise ValueError("protocol hash mismatch")
    if (
        public_provider != protocol["provider"]
        or digest(inputs) != protocol["source_inputs_sha256"]
    ):
        raise ValueError("provider or source input differs")
    config = RunConfig(**protocol["config"])
    config.validate()
    if config.concurrency != 1 or protocol["order"] != ["full", "fixed", "agent"]:
        raise ValueError("unsupported recovery protocol")
    all_tasks = read_inputs(inputs)
    tasks = [t for t in all_tasks if t.document_id in protocol["document_ids"]]
    if [t.case_id for t in tasks] != protocol["case_ids"]:
        raise ValueError("protocol case order differs")
    interrupted_mode = interruption["interrupted_mode"]
    if interrupted_mode not in {"fixed", "agent"}:
        raise ValueError("recovery currently supports tool-strategy interruptions")
    index = protocol["order"].index(interrupted_mode)
    if [r["mode"] for r in receipt["runs"]] != protocol["order"][:index]:
        raise ValueError("finished strategy receipts differ")
    states = {}
    for record in receipt["runs"]:
        path = source / record["mode"]
        if digest(path / "manifest.json") != record["manifest_sha256"]:
            raise ValueError("source receipt hash mismatch")
        states[record["mode"]] = validate_run(path, protocol, tasks)
    partial_path = source / interrupted_mode
    expected_event_hash = interruption.get(f"{interrupted_mode}_events_sha256")
    if (
        expected_event_hash is None
        or digest(partial_path / "events.jsonl") != expected_event_hash
    ):
        raise ValueError("interrupted source changed since observation")
    states[interrupted_mode] = validate_run(
        partial_path, protocol, tasks, partial_run=True
    )
    original_manifest, old_events = states[interrupted_mode]
    missing = tasks[len(old_events) :]
    settings = {}
    for mode in ("fixed", "agent"):
        raw = protocol["profiles"][mode]["settings"]
        settings[mode] = AgentConfig(
            **{k: v for k, v in raw.items() if k in AgentConfig.model_fields}
        )
        if execution_profile(mode, settings[mode]) != protocol["profiles"][mode]:
            raise ValueError("current prompt/profile differs")
    if not missing:
        raise ValueError("all records present; finalize separately without retry")
    known_calls = sum(len(e["attempts"]) for e in old_events)
    known_tokens = sum(
        a["input_token_estimate"] + config.max_output_tokens
        for e in old_events
        for a in e["attempts"]
    )
    known_seconds = sum(e["duration_ms"] for e in old_events) / 1000
    bounds = settings[interrupted_mode]
    # A worker may finish multiple cases before the writer persists them.
    # Without a per-request journal, reserve every absent case's allowance;
    # sequential execution alone does not prove only one request was lost.
    unknown_cases = len(missing)
    remainder = replace(
        config,
        max_calls=config.max_calls
        - known_calls
        - unknown_cases * bounds.max_model_calls,
        max_reserved_tokens=config.max_reserved_tokens
        - known_tokens
        - unknown_cases * bounds.max_reserved_tokens,
        max_seconds=config.max_seconds
        - known_seconds
        - unknown_cases * bounds.max_seconds,
    )
    remainder.validate()
    source_hashes = {
        str(p.relative_to(source)): digest(p) for p in source.rglob("*") if p.is_file()
    }
    output.mkdir(parents=True)
    shutil.copyfile(source / "protocol.json", output / "protocol.json")
    recovery = output / "recovery"
    recovery.mkdir()
    plan = {
        "schema_version": "comparison-recovery/v1",
        "source": str(source.resolve()),
        "source_hashes": source_hashes,
        "interrupted_mode": interrupted_mode,
        "reused_case_ids": [e["case_id"] for e in old_events],
        "pending_case_ids": [t.case_id for t in missing],
        "unknown_prior_calls": None,
        "unknown_prior_usage": None,
        "unknown_case_allowance_reserved": {
            "cases": unknown_cases,
            "calls": unknown_cases * bounds.max_model_calls,
            "tokens": unknown_cases * bounds.max_reserved_tokens,
            "seconds": unknown_cases * bounds.max_seconds,
        },
        "known_prior_calls": known_calls,
        "remaining_global_budget": remainder.__dict__,
        "policy": "reuse all terminal records regardless of outcome; retry only absent cases; retain original sources; no billing/call zero assumption",
    }
    write_json(recovery / "plan.json", plan)
    summary = {
        "protocol_sha256": digest(output / "protocol.json"),
        "status": "running",
        "runs": [],
        "recovery_plan_sha256": digest(recovery / "plan.json"),
    }
    write_json(output / "experiment.json", summary)
    for mode in protocol["order"]:
        if mode in states and mode != interrupted_mode:
            shutil.copytree(source / mode, output / mode)
            manifest = states[mode][0]
        elif mode == interrupted_mode:
            shutil.copytree(partial_path, recovery / "original-interrupted")
            pending = recovery / "pending-inputs.jsonl"
            pending.write_text(
                "".join(t.model_dump_json() + "\n" for t in missing),
                encoding="utf-8",
                newline="\n",
            )
            time.sleep(config.min_request_interval)
            supplement = run(
                pending,
                recovery / "supplement",
                provider=provider,
                public_provider=public_provider,
                config=remainder,
                task_executor=partial(
                    execute_agent, settings=settings[mode], mode=mode
                ),
                execution_profile=protocol["profiles"][mode],
            )
            # Refuse to combine artifacts if another process touched the source.
            if any(digest(source / p) != h for p, h in source_hashes.items()):
                raise ValueError("source changed during recovery")
            new_events = read_lines(recovery / "supplement/events.jsonl")
            events = old_events + new_events
            if [e["case_id"] for e in events] != protocol["case_ids"]:
                raise ValueError("recovered cohort differs")
            target = output / mode
            shutil.copytree(partial_path, target)
            for filename, rows in (
                ("events.jsonl", events),
                ("predictions.jsonl", [e["decision"] for e in events]),
            ):
                (target / filename).write_text(
                    "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows),
                    encoding="utf-8",
                    newline="\n",
                )
            statuses = Counter(e["decision"]["status"] for e in events)
            manifest = {
                **original_manifest,
                "status": "finished",
                "finished_at": supplement["finished_at"],
                "calls": known_calls + supplement["calls"],
                "reserved_tokens": known_tokens + supplement["reserved_tokens"],
                "duration_seconds": round(
                    known_seconds + supplement["duration_seconds"], 2
                ),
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
                    "original_manifest_sha256": digest(partial_path / "manifest.json"),
                    "supplement_manifest_sha256": digest(
                        recovery / "supplement/manifest.json"
                    ),
                    "accounting": "calls, reserved tokens and duration are recorded lower bounds; absent cases have unknown prior work; offline gap excluded",
                    "unknown_prior_calls": None,
                    "unknown_prior_usage": None,
                },
            }
            write_json(target / "manifest.json", manifest)
        else:
            time.sleep(config.min_request_interval)
            manifest = run(
                inputs,
                output / mode,
                provider=provider,
                public_provider=public_provider,
                config=config,
                document_limit=len(protocol["document_ids"]),
                task_executor=partial(
                    execute_agent, settings=settings[mode], mode=mode
                ),
                execution_profile=protocol["profiles"][mode],
            )
        summary["runs"].append(
            {
                "mode": mode,
                "cases": manifest["cases"],
                "calls": manifest["calls"],
                "outcome": manifest["outcome"],
                "abort_code": manifest["abort_code"],
                "selected_inputs_sha256": manifest["selected_inputs_sha256"],
                "manifest_sha256": digest(output / mode / "manifest.json"),
            }
        )
        write_json(output / "experiment.json", summary)
        print(json.dumps(summary["runs"][-1]), flush=True)
        if manifest["abort_code"]:
            summary["status"] = "stopped"
            break
    else:
        summary["status"] = "finished"
    summary["unrun_modes"] = [
        m for m in protocol["order"] if m not in {r["mode"] for r in summary["runs"]}
    ]
    write_json(output / "experiment.json", summary)
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--inputs", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--env-file", type=Path, default=Path(".env"))
    args = parser.parse_args()
    public = read_json(args.source / "protocol.json")["provider"]
    provider = ProviderConfig.from_env(
        args.env_file, site=public["site"], model=public["requested_model"]
    )
    result = resume(
        args.source,
        args.inputs,
        args.output,
        provider=ChatProvider(provider),
        public_provider=provider.public(),
    )
    return 0 if result["status"] == "finished" else 2


if __name__ == "__main__":
    raise SystemExit(main())
