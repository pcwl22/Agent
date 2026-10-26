"""Freeze one initial run and self/reviewer branches for each selected protocol."""

import argparse
import json
import time
from dataclasses import asdict
from functools import partial
from pathlib import Path

from app.verification.adjudication import (
    AdjudicationConfig,
    adjudication_profile,
    execute_adjudicated,
)
from app.verification.agent import execute_agent, execution_profile
from app.verification.baseline import RunConfig, digest, read_inputs, run
from app.verification.provider import ChatProvider, ProviderConfig


def compare_adjudication(
    inputs,
    output,
    *,
    provider,
    public_provider,
    config,
    settings,
    cases=3,
    versions=("v2",),
    document_ids=None,
    initial_version="v4",
):
    config.validate()
    if (
        not versions
        or len(set(versions)) != len(versions)
        or set(versions) - {"v2", "v3", "v4", "v5", "v5.1"}
    ):
        raise ValueError("choose distinct v2/v3/v4/v5/v5.1 protocols")
    if initial_version not in {"v4", "v5"}:
        raise ValueError("choose v4/v5 initial protocol")
    if config.concurrency != 1 or output.exists():
        raise ValueError(
            "require single concurrency, positive cases and a new output directory"
        )
    source_hash = digest(inputs)
    tasks = read_inputs(inputs)
    if document_ids is not None:
        if (
            cases is not None
            or not document_ids
            or len(set(document_ids)) != len(document_ids)
            or not set(document_ids) <= {t.document_id for t in tasks}
        ):
            raise ValueError(
                "choose distinct known whole documents without a case limit"
            )
        selected = [t for t in tasks if t.document_id in document_ids]
        cases = len(selected)
    else:
        if cases is None or cases < 1:
            raise ValueError("case limit must be positive")
        selected = tasks[:cases]
    if len(selected) != cases or digest(inputs) != source_hash:
        raise ValueError("insufficient or changed inputs")
    arms = {
        (mode if len(versions) == 1 else f"{version}-{mode}"): (mode, version)
        for version in versions
        for mode in ("self", "reviewer")
    }
    if initial_version == "v5":
        from app.verification.bound_adjudication import initial_profile

        shared_initial_profile = initial_profile(settings.initial)
    else:
        shared_initial_profile = execution_profile("agent", settings.initial, "v4")
    profiles = {
        "initial": shared_initial_profile,
        **{
            arm: adjudication_profile(mode, settings, version, shared_initial_profile)
            for arm, (mode, version) in arms.items()
        },
    }
    files = sorted(Path(__file__).parent.glob("*.py"))
    hashes = {p.name: digest(p) for p in files}
    output.mkdir(parents=True)
    protocol = {
        "schema_version": "paired-adjudication-comparison/v1",
        "case_ids": [t.case_id for t in selected],
        "source_inputs_sha256": source_hash,
        "inference_sources": hashes,
        "provider": public_provider,
        "config": asdict(config),
        "profiles": profiles,
        "order": list(profiles),
        "selection": "first N cases in input order, before inference, no gold selection",
        "stop_policy": "first provider abort stops later arms; no endpoint rotation",
        "accounting": "initial runs once; each branch reports only new calls plus a separate reused initial count. Compare initial+branch cost; actual total counts initial once.",
        "note": "One paired development smoke. Role/context change together; fixed arm order; protocol versions differ in validation and expressiveness as well as output burden; no significance or generalization claim.",
    }
    if document_ids is not None:
        protocol["selection"] = (
            "all cases from explicitly frozen document IDs, in source input order; no gold selection"
        )
        protocol["document_ids"] = list(dict.fromkeys(t.document_id for t in selected))
    (output / "protocol.json").write_text(
        json.dumps(protocol, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    summary = {
        "protocol_sha256": digest(output / "protocol.json"),
        "status": "running",
        "runs": [],
    }
    cache = {}

    def save():
        (output / "experiment.json").write_text(
            json.dumps(summary, indent=2) + "\n", encoding="utf-8"
        )

    save()
    for mode, profile in profiles.items():
        if digest(inputs) != source_hash or any(
            digest(p) != hashes[p.name] for p in files
        ):
            raise ValueError("input or inference code changed after freeze")
        if summary["runs"]:
            time.sleep(config.min_request_interval)
        if mode == "initial":
            if initial_version == "v5":
                from app.verification.bound_adjudication import execute_initial

                executor = partial(execute_initial, settings=settings.initial)
            else:
                executor = partial(
                    execute_agent, settings=settings.initial, policy="v4"
                )
        else:
            if (
                digest(output / "initial/manifest.json")
                != summary["runs"][0]["manifest_sha256"]
            ):
                raise ValueError("initial manifest changed")

            def executor(task, provider, config, budget, arm=mode, cache=cache):
                mode, version = arms[arm]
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
            case_limit=cases if document_ids is None else None,
            document_ids=document_ids,
            task_executor=executor,
            execution_profile=profile,
        )
        summary["runs"].append(
            {
                "mode": mode,
                "cases": manifest["cases"],
                "calls": manifest["calls"],
                "outcome": manifest["outcome"],
                "abort_code": manifest["abort_code"],
                "manifest_sha256": digest(output / mode / "manifest.json"),
            }
        )
        save()
        print(json.dumps(summary["runs"][-1]), flush=True)
        if manifest["abort_code"]:
            summary["status"] = "stopped"
            break
        if mode == "initial":
            if digest(output / "initial/events.jsonl") != manifest["events_sha256"]:
                raise ValueError("initial events changed")
            cache = {
                r["case_id"]: r
                for r in [
                    json.loads(line)
                    for line in (output / "initial/events.jsonl")
                    .read_text(encoding="utf-8")
                    .splitlines()
                ]
            }
    else:
        summary["status"] = "finished"
    summary["unrun_modes"] = [
        m for m in profiles if m not in {r["mode"] for r in summary["runs"]}
    ]
    save()
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inputs", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--env-file", type=Path, default=Path(".env"))
    parser.add_argument("--site", type=int, required=True)
    parser.add_argument("--model", required=True)
    cohort = parser.add_mutually_exclusive_group()
    cohort.add_argument("--cases", type=int)
    cohort.add_argument("--document-ids", nargs="+")
    parser.add_argument("--max-seconds", type=float, default=1800)
    parser.add_argument(
        "--protocols", nargs="+", choices=("v2", "v3", "v4", "v5", "v5.1"), default=["v2"]
    )
    parser.add_argument("--initial-protocol", choices=("v4", "v5"), default="v4")
    args = parser.parse_args()
    provider = ProviderConfig.from_env(args.env_file, site=args.site, model=args.model)
    cases = args.cases if args.cases is not None else (None if args.document_ids else 3)
    count = (
        cases
        if cases is not None
        else sum(t.document_id in args.document_ids for t in read_inputs(args.inputs))
    )
    result = compare_adjudication(
        args.inputs,
        args.output,
        provider=ChatProvider(provider),
        public_provider=provider.public(),
        config=RunConfig(
            concurrency=1,
            max_calls=count * 10,
            max_seconds=args.max_seconds,
            max_output_tokens=4096,
            request_timeout=60,
            min_request_interval=6,
            max_rate_limit_events=1,
        ),
        settings=AdjudicationConfig(),
        cases=cases,
        versions=tuple(args.protocols),
        document_ids=tuple(args.document_ids) if args.document_ids else None,
        initial_version=args.initial_protocol,
    )
    return 0 if result["status"] == "finished" else 2


if __name__ == "__main__":
    raise SystemExit(main())
