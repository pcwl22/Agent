"""Same-endpoint, frozen v5 model comparison with a same-model self-review control."""

import argparse
import json
import time
from dataclasses import asdict
from pathlib import Path

from app.verification.adjudication import AdjudicationConfig, adjudication_profile
from app.verification.adjudication_runner import compare_adjudication
from app.verification.baseline import RunConfig, digest, read_inputs, snapshot_code
from app.verification.bound_adjudication import initial_profile
from app.verification.provider import ChatProvider, ProviderConfig


def source_hashes():
    return {p.name: digest(p) for p in sorted(Path(__file__).parent.glob("*.py"))}


def compare_models(inputs, output, *, participants, config, settings, cases):
    """Participants are (provider, sanitized public configuration) pairs, in order."""
    config.validate()
    if (
        config.concurrency != 1
        or output.exists()
        or type(cases) is not int
        or cases < 1
    ):
        raise ValueError(
            "require single concurrency, positive case count and new output"
        )
    public = [p[1] for p in participants]
    if len(public) < 2 or any(
        set(p) - {"endpoint", "requested_model", "site"}
        or not isinstance(p.get("requested_model"), str)
        or not p["requested_model"].strip()
        or not isinstance(p.get("endpoint"), str)
        or not p["endpoint"]
        for p in public
    ):
        raise ValueError("require at least two sanitized model configurations")
    names = [p["requested_model"] for p in public]
    if len(set(names)) != len(names) or len({p["endpoint"] for p in public}) != 1:
        raise ValueError("require distinct models on the same endpoint")
    tasks = read_inputs(inputs)[:cases]
    if len(tasks) != cases:
        raise ValueError("insufficient inputs")
    initial = initial_profile(settings.initial)
    profiles = {
        "initial": initial,
        **{
            mode: adjudication_profile(mode, settings, "v5", initial)
            for mode in ("self", "reviewer")
        },
    }
    protocol = {
        "schema_version": "cross-model-v5/v1",
        "inputs_sha256": digest(inputs),
        "case_ids": [t.case_id for t in tasks],
        "participants": public,
        "profiles": profiles,
        "config": asdict(config),
        "inference_sources": source_hashes(),
        "order": [
            {"model": p["requested_model"], "directory": f"model-{i}"}
            for i, p in enumerate(public, 1)
        ],
        "stop_policy": "first provider abort stops all subsequent arms and models; no endpoint rotation",
        "selection": "first N input cases, fixed before inference, no gold access",
        "limitations": "One fixed-order development comparison. Each model generates its own initial; its two branches share that exact initial. A model change is not a multi-agent gain. Aliases and reported usage do not verify model identity, tokenization or pricing.",
    }
    output.mkdir(parents=True)
    (output / "protocol.json").write_text(
        json.dumps(protocol, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    snapshot_code(output)
    record = {
        "protocol_sha256": digest(output / "protocol.json"),
        "status": "running",
        "runs": [],
        "unrun_models": names,
    }

    def save():
        (output / "experiment.json").write_text(
            json.dumps(record, indent=2) + "\n", encoding="utf-8"
        )

    save()
    for i, (provider, public_provider) in enumerate(participants, 1):
        if i > 1:
            time.sleep(config.min_request_interval)
        if (
            digest(inputs) != protocol["inputs_sha256"]
            or source_hashes() != protocol["inference_sources"]
        ):
            raise ValueError("input or inference code changed after freeze")
        directory = f"model-{i}"
        result = compare_adjudication(
            inputs,
            output / directory,
            provider=provider,
            public_provider=public_provider,
            config=config,
            settings=settings,
            cases=cases,
            versions=("v5",),
            initial_version="v5",
        )
        nested = json.loads(
            (output / directory / "protocol.json").read_text(encoding="utf-8")
        )
        if nested["profiles"] != profiles or nested["case_ids"] != protocol["case_ids"]:
            raise ValueError("nested comparison differs from frozen profiles/cohort")
        record["runs"].append(
            {
                "model": public_provider["requested_model"],
                "directory": directory,
                "status": result["status"],
                "experiment_sha256": digest(output / directory / "experiment.json"),
                "actual_model_calls": sum(r["calls"] for r in result["runs"]),
            }
        )
        record["unrun_models"] = names[i:]
        save()
        if result["status"] != "finished":
            record["status"] = "stopped"
            break
    else:
        record["status"] = "finished"
    save()
    return record


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inputs", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--site", type=int, required=True)
    parser.add_argument("--models", nargs="+", required=True)
    parser.add_argument("--env-file", type=Path, default=Path(".env"))
    parser.add_argument("--cases", type=int, default=6)
    args = parser.parse_args()
    configs = [
        ProviderConfig.from_env(args.env_file, site=args.site, model=m)
        for m in args.models
    ]
    result = compare_models(
        args.inputs,
        args.output,
        participants=[(ChatProvider(c), c.public()) for c in configs],
        config=RunConfig(
            concurrency=1,
            max_calls=args.cases * 10,
            max_seconds=900,
            max_output_tokens=4096,
            request_timeout=60,
            min_request_interval=6,
            max_rate_limit_events=1,
        ),
        settings=AdjudicationConfig(),
        cases=args.cases,
    )
    return 0 if result["status"] == "finished" else 2


if __name__ == "__main__":
    raise SystemExit(main())
