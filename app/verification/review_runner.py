"""Freeze and run reviewer/self-review arms with identical per-stage ceilings."""

import argparse
import json
import time
from dataclasses import asdict
from functools import partial
from pathlib import Path

from app.verification.baseline import RunConfig, digest, read_inputs, run
from app.verification.provider import ChatProvider, ProviderConfig
from app.verification.review import ReviewConfig, execute_review, review_profile


def compare_reviews(
    inputs, output, *, provider, public_provider, config, settings, cases=3
):
    config.validate()
    if cases < 1 or config.concurrency != 1:
        raise ValueError("positive case limit and single concurrency required")
    if output.exists():
        raise ValueError("comparison output exists; use a new ID")
    source_hash = digest(inputs)
    selected = read_inputs(inputs)[:cases]
    if digest(inputs) != source_hash or len(selected) != cases:
        raise ValueError("input changed or insufficient cases")
    profiles = {mode: review_profile(mode, settings) for mode in ("self", "reviewer")}
    source_files = sorted(Path(__file__).parent.glob("*.py"))
    source_hashes = {p.name: digest(p) for p in source_files}
    output.mkdir(parents=True)
    protocol = {
        "schema_version": "contract-review-comparison/v1",
        "source_inputs_sha256": source_hash,
        "case_ids": [t.case_id for t in selected],
        "provider": public_provider,
        "config": asdict(config),
        "profiles": profiles,
        "inference_sources": source_hashes,
        "order": list(profiles),
        "selection": "first N input cases before inference, independent of labels/outcomes",
        "stop_policy": "first provider abort stops subsequent arms; no site rotation",
        "note": "Equal budget ceilings, not equal actual usage. Each arm generates its own initial draft. Reviewer changes role and context together. Small partial-document engineering smoke, not an efficacy trial.",
    }
    (output / "protocol.json").write_text(
        json.dumps(protocol, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    summary = {
        "protocol_sha256": digest(output / "protocol.json"),
        "status": "running",
        "runs": [],
    }

    def save():
        (output / "experiment.json").write_text(
            json.dumps(summary, indent=2) + "\n", encoding="utf-8"
        )

    save()
    for mode, profile in profiles.items():
        if digest(inputs) != source_hash:
            raise ValueError("inputs changed after protocol freeze")
        if any(digest(p) != source_hashes[p.name] for p in source_files):
            raise ValueError("inference code changed after protocol freeze")
        if summary["runs"]:
            time.sleep(config.min_request_interval)
        manifest = run(
            inputs,
            output / mode,
            provider=provider,
            public_provider=public_provider,
            config=config,
            case_limit=cases,
            task_executor=partial(execute_review, settings=settings, mode=mode),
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
    parser.add_argument("--cases", type=int, default=3)
    parser.add_argument("--max-calls", type=int, default=48)
    parser.add_argument("--max-seconds", type=float, default=1800)
    args = parser.parse_args()
    provider = ProviderConfig.from_env(args.env_file, site=args.site, model=args.model)
    summary = compare_reviews(
        args.inputs,
        args.output,
        provider=ChatProvider(provider),
        public_provider=provider.public(),
        config=RunConfig(
            concurrency=1,
            max_calls=args.max_calls,
            max_seconds=args.max_seconds,
            max_output_tokens=2048,
            request_timeout=60,
            min_request_interval=6,
            max_rate_limit_events=1,
        ),
        settings=ReviewConfig(),
        cases=args.cases,
    )
    return 0 if summary["status"] == "finished" else 2


if __name__ == "__main__":
    raise SystemExit(main())
