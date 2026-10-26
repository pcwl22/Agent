"""Freeze and run three input-only strategies sequentially on whole documents."""

import argparse
import json
import time
from dataclasses import asdict
from functools import partial
from pathlib import Path

from app.verification.agent import AgentConfig, execute_agent, execution_profile
from app.verification.baseline import RunConfig, digest, read_inputs, run
from app.verification.prompt import VERSION, prompt_hash
from app.verification.provider import ChatProvider, ProviderConfig


def compare(
    inputs, output, *, provider, public_provider, config, settings, documents=2
):
    config.validate()
    if documents < 1 or config.concurrency != 1:
        raise ValueError("positive document limit and sequential requests required")
    if output.exists():
        raise ValueError("experiment output exists; choose a new ID")
    source_hash = digest(inputs)
    tasks = read_inputs(inputs)
    chosen = list(dict.fromkeys(t.document_id for t in tasks))[:documents]
    selected = [t for t in tasks if t.document_id in chosen]
    if digest(inputs) != source_hash:
        raise ValueError("source inputs changed")
    profiles = {
        "full": {
            "name": "full-contract-single-model",
            "prompt_version": VERSION,
            "prompt_sha256": prompt_hash(),
            "settings": {},
        },
        **{mode: execution_profile(mode, settings) for mode in ("fixed", "agent")},
    }
    output.mkdir(parents=True)
    protocol = {
        "schema_version": "contract-verification-comparison/v1",
        "source_inputs_sha256": source_hash,
        "document_ids": chosen,
        "case_ids": [t.case_id for t in selected],
        "provider": public_provider,
        "config": asdict(config),
        "profiles": profiles,
        "order": list(profiles),
        "selection": "first documents in input order, every hypothesis, no gold access",
        "stop_policy": "stop subsequent strategies after any provider abort; no key/site rotation",
        "note": "Same model/output/context/global ceilings; adaptive strategy also has per-case budgets. Compare actual usage; not equal actual cost.",
    }
    (output / "protocol.json").write_text(
        json.dumps(protocol, indent=2) + "\n", encoding="utf-8"
    )
    results = []
    summary = {
        "protocol_sha256": digest(output / "protocol.json"),
        "status": "running",
        "runs": results,
    }
    summary_path = output / "experiment.json"

    def save():
        summary_path.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")

    save()
    for mode, profile in profiles.items():
        if digest(inputs) != source_hash:
            raise ValueError("source inputs changed during experiment")
        if results:
            # Separate per-run gates must also pace the strategy boundary.
            time.sleep(config.min_request_interval)
        kwargs = (
            {}
            if mode == "full"
            else {
                "task_executor": partial(execute_agent, settings=settings, mode=mode),
                "execution_profile": profile,
            }
        )
        manifest = run(
            inputs,
            output / mode,
            provider=provider,
            public_provider=public_provider,
            config=config,
            document_limit=documents,
            **kwargs,
        )
        if (
            results
            and manifest["selected_inputs_sha256"]
            != results[0]["selected_inputs_sha256"]
        ):
            raise ValueError("strategy cohorts differ")
        results.append(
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
        save()
        print(json.dumps(results[-1]), flush=True)
        if manifest["abort_code"]:
            summary["status"] = "stopped"
            break
    else:
        summary["status"] = "finished"
    summary["unrun_modes"] = [
        mode for mode in profiles if mode not in {r["mode"] for r in results}
    ]
    save()
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inputs", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--site", type=int, required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("--env-file", type=Path, default=Path(".env"))
    parser.add_argument("--documents", type=int, default=2)
    parser.add_argument("--max-calls", type=int, default=340)
    parser.add_argument("--max-seconds", type=float, default=3600)
    args = parser.parse_args()
    provider = ProviderConfig.from_env(args.env_file, site=args.site, model=args.model)
    summary = compare(
        args.inputs,
        args.output,
        provider=ChatProvider(provider),
        public_provider=provider.public(),
        documents=args.documents,
        config=RunConfig(
            concurrency=1,
            max_output_tokens=2048,
            request_timeout=60,
            min_request_interval=6,
            max_rate_limit_events=1,
            max_calls=args.max_calls,
            max_seconds=args.max_seconds,
        ),
        settings=AgentConfig(),
    )
    return 0 if summary["status"] == "finished" else 2


if __name__ == "__main__":
    raise SystemExit(main())
