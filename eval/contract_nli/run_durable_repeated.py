"""Frozen durable development repeats; defer all scoring until collection ends."""

from __future__ import annotations

import argparse
import json
import shutil
import time
from dataclasses import asdict
from pathlib import Path

from app.verification.adjudication import AdjudicationConfig, adjudication_profile
from app.verification.baseline import RunConfig, digest, read_inputs
from app.verification.bound_adjudication import initial_profile
from app.verification.durable_runner import atomic_json, run_durable
from app.verification.provider import ChatProvider, ProviderConfig
from app.verification.request_journal import writer_lock


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def sources():
    return {
        p.as_posix(): digest(p)
        for folder in (Path("app/verification"), Path("eval/contract_nli"))
        for p in sorted(folder.glob("*.py"))
    }


def run_repeated(
    dataset,
    output,
    *,
    provider,
    public_provider,
    config,
    settings,
    document_ids,
    repeats=3,
    resume=False,
):
    """No gold access here. A stopped repeat terminates the entire batch."""
    config.validate()
    if not 1 <= repeats <= 10:
        raise ValueError("repeats must be 1..10")
    if config.concurrency != 1 or config.max_rate_limit_events != 1:
        raise ValueError("single concurrency and first-429 stop required")
    tasks = read_inputs(dataset / "inputs.jsonl")
    if (
        not document_ids
        or len(set(document_ids)) != len(document_ids)
        or not set(document_ids) <= {t.document_id for t in tasks}
    ):
        raise ValueError("select complete known documents")
    initial = initial_profile(settings.initial)
    plan = {
        "schema_version": "durable-repeated-development/v1",
        "inputs_sha256": digest(dataset / "inputs.jsonl"),
        "manifest_sha256": digest(dataset / "manifest.json"),
        "document_ids": list(document_ids),
        "case_ids": [t.case_id for t in tasks if t.document_id in document_ids],
        "order": [f"repeat-{i + 1}" for i in range(repeats)],
        "provider": public_provider,
        "config": asdict(config),
        "settings": settings.model_dump(mode="json"),
        "sources": sources(),
        "profiles": {
            "initial": initial,
            **{
                mode: adjudication_profile(mode, settings, "v5.1", initial)
                for mode in ("self", "reviewer")
            },
        },
        "policy": "Stop all later repeats on any non-finished repeat. Resume only recoverable interruption with original budgets; unknown inflight blocks. No gold scoring before whole batch ends. No site rotation or selective reruns.",
        "limitations": "Previously observed public development documents; fixed arm order, no seed guarantee or independent-sample assumption across repeats. No held-out efficacy claim.",
    }
    if resume != output.exists():
        raise ValueError("new batch needs fresh output; resume needs existing output")
    output.mkdir(parents=True, exist_ok=True)
    with writer_lock(output / "batch.lock"):
        if resume:
            if read(output / "plan.json") != plan:
                raise ValueError("frozen batch plan changed")
            prior = read(output / "batch.json")
            if prior["status"] not in {"running", "interrupted"}:
                raise ValueError("terminal batch cannot be resumed")
        else:
            if (output / "plan.json").exists():
                raise ValueError("batch already initialized")
            atomic_json(output / "plan.json", plan)
            for name in plan["sources"]:
                target = output / "code" / name
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(name, target)
        record = {
            "plan_sha256": digest(output / "plan.json"),
            "status": "running",
            "runs": [],
            "unrun_repeats": plan["order"],
            "active_repeat": None,
        }
        atomic_json(output / "batch.json", record)
        try:
            for i, name in enumerate(plan["order"]):
                if (
                    sources() != plan["sources"]
                    or digest(dataset / "inputs.jsonl") != plan["inputs_sha256"]
                    or digest(dataset / "manifest.json") != plan["manifest_sha256"]
                    or digest(output / "plan.json") != record["plan_sha256"]
                ):
                    raise ValueError("frozen sources or inputs changed")
                directory = output / name
                previous = (
                    read(directory / "experiment.json")
                    if (directory / "experiment.json").exists()
                    else None
                )
                record["active_repeat"] = name
                atomic_json(output / "batch.json", record)
                if previous and previous["status"] in {
                    "finished",
                    "stopped",
                    "blocked",
                }:
                    result = previous
                else:
                    # Separate journals preserve their own clocks; also space calls across repeats.
                    if i or resume:
                        time.sleep(config.min_request_interval)
                    result = run_durable(
                        dataset / "inputs.jsonl",
                        directory,
                        provider=provider,
                        public_provider=public_provider,
                        config=config,
                        settings=settings,
                        document_ids=document_ids,
                        resume=directory.exists(),
                    )
                record["runs"].append(
                    {
                        "repeat": name,
                        "status": result["status"],
                        "reason": result["reason"],
                        "experiment_sha256": digest(directory / "experiment.json"),
                    }
                )
                record["active_repeat"] = None
                record["unrun_repeats"] = plan["order"][i + 1 :]
                if result["status"] != "finished":
                    record["status"] = result["status"]
                    break
                atomic_json(output / "batch.json", record)
            else:
                record["status"] = "finished"
        except BaseException:
            record["status"] = "interrupted"
            raise
        finally:
            atomic_json(output / "batch.json", record)
        return record


def audit_batch(dataset, output, analysis):
    """Audit all collected repeats and report each separately, including failures."""
    from eval.contract_nli.analyze_durable import analyze_durable

    with writer_lock(output / "batch.lock"):
        record, plan = read(output / "batch.json"), read(output / "plan.json")
        if record["status"] not in {"finished", "stopped"}:
            raise ValueError("collection has not ended; do not read gold")
        if (
            digest(output / "plan.json") != record["plan_sha256"]
            or sources() != plan["sources"]
        ):
            raise ValueError("frozen plan or source changed")
        names = [r["repeat"] for r in record["runs"]]
        if (
            names != plan["order"][: len(names)]
            or record["unrun_repeats"] != plan["order"][len(names) :]
            or (record["status"] == "finished" and names != plan["order"])
        ):
            raise ValueError("batch does not match planned order")
        statuses = [r["status"] for r in record["runs"]]
        expected = ["finished"] * len(statuses)
        if record["status"] == "stopped" and expected:
            expected[-1] = "stopped"
        if not statuses or statuses != expected:
            raise ValueError(
                "batch continued after stop or has invalid terminal status"
            )
        analysis.mkdir(parents=True, exist_ok=False)
        reports = []
        for item in record["runs"]:
            directory = output / item["repeat"]
            if digest(directory / "experiment.json") != item["experiment_sha256"]:
                raise ValueError("repeat receipt changed")
            protocol = read(directory / "protocol.json")
            for key in ("case_ids", "document_ids", "provider", "config", "profiles"):
                if protocol[key] != plan[key]:
                    raise ValueError("repeat does not match batch plan")
            report = analyze_durable(dataset, directory, analysis / item["repeat"])
            if report["status"] != item["status"]:
                raise ValueError("repeat status differs")
            reports.append({"repeat": item["repeat"], **report})
        complete = [r["repeat"] for r in reports if r["paired_comparison_complete"]]
        keys = (
            "recorded_requests",
            "known_usage_requests",
            "unknown_usage_requests",
            "unknown_inflight",
            "known_prompt_tokens",
            "known_completion_tokens",
        )
        result = {
            "schema_version": "durable-repeated-audit/v1",
            "status": record["status"],
            "plan_sha256": record["plan_sha256"],
            "planned_repeats": len(plan["order"]),
            "complete_paired_repeats": complete,
            "unrun_repeats": record["unrun_repeats"],
            "results": reports,
            "accounting": {k: sum(r["accounting"][k] for r in reports) for k in keys},
            "cost": None,
            "limitations": plan["limitations"],
            "aggregation_note": "Per-repeat paired metrics only. Repeated cases are not additional independent examples; incomplete arms are not scored or pooled.",
        }
        atomic_json(analysis / "summary.json", result)
        shutil.copy2(output / "plan.json", analysis / "plan.json")
        shutil.copy2(output / "batch.json", analysis / "batch.json")
        return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--document-ids", nargs="+", required=True)
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--site", type=int, required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("--resume", action="store_true")
    args = parser.parse_args()
    provider = ProviderConfig.from_env(Path(".env"), site=args.site, model=args.model)
    result = run_repeated(
        args.dataset,
        args.output,
        provider=ChatProvider(provider),
        public_provider=provider.public(),
        config=RunConfig(
            concurrency=1,
            max_rate_limit_events=1,
            max_calls=340,
            max_seconds=5400,
            min_request_interval=10,
            request_timeout=60,
            max_output_tokens=4096,
        ),
        settings=AdjudicationConfig(),
        document_ids=tuple(args.document_ids),
        repeats=args.repeats,
        resume=args.resume,
    )
    if result["status"] in {"finished", "stopped"}:
        report = audit_batch(args.dataset, args.output, args.output / "analysis")
        print(
            json.dumps(
                {
                    k: report[k]
                    for k in (
                        "status",
                        "complete_paired_repeats",
                        "unrun_repeats",
                        "accounting",
                    )
                }
            ),
            flush=True,
        )
    return 0 if result["status"] == "finished" else 2


if __name__ == "__main__":
    raise SystemExit(main())
