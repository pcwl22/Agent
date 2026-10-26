"""Prepare then execute a frozen small development comparison, without inference gold."""

import argparse
import json
import shutil
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path

from app.verification.adjudication import AdjudicationConfig
from app.verification.baseline import RunConfig, digest, read_inputs
from app.verification.controller_comparison import DEFAULT_ORDER, SERVICE_POLICY
from app.verification.durable_runner import atomic_json, run_durable
from app.verification.provider import ChatProvider, ProviderConfig, ProviderError
from app.verification.request_journal import fingerprint, writer_lock


def sources():
    return {
        p.as_posix(): digest(p)
        for folder in (Path("app/verification"), Path("eval/contract_nli"))
        for p in sorted(folder.glob("*.py"))
    }


def prepare(dataset, output, public_provider, *, document_id="13", count=6):
    if output.exists():
        raise ValueError("prepare requires a fresh directory")
    if not 1 <= count <= 17:
        raise ValueError("pilot count must be 1..17")
    tasks = [
        t for t in read_inputs(dataset / "inputs.jsonl") if t.document_id == document_id
    ][:count]
    if len(tasks) != count:
        raise ValueError("not enough known hypotheses")
    manifest = json.loads((dataset / "manifest.json").read_text(encoding="utf-8"))
    if (
        manifest["split"] != "dev"
        or digest(dataset / "inputs.jsonl") != manifest["inputs_sha256"]
    ):
        raise ValueError("use matching prepared development inputs")
    config = RunConfig(
        concurrency=1,
        max_attempts=1,
        max_rate_limit_events=1,
        max_calls=60,
        max_seconds=1200,
        min_request_interval=10,
        request_timeout=60,
        max_output_tokens=4096,
    )
    config.validate()
    plan = {
        "schema_version": "frozen-controller-pilot/v1",
        "prepared_at_utc": datetime.now(timezone.utc).isoformat(),
        "provider": public_provider,
        "document_ids": [document_id],
        "case_ids": [t.case_id for t in tasks],
        "selection": "First hypotheses in prepared input order; previously observed dev document; complete source text retained; no gold selection.",
        "selected_inputs_sha256": fingerprint(
            [t.model_dump(mode="json") for t in tasks]
        ),
        "inputs_sha256": digest(dataset / "inputs.jsonl"),
        "manifest_sha256": digest(dataset / "manifest.json"),
        "sources": sources(),
        "order": list(DEFAULT_ORDER),
        "config_per_arm": asdict(config),
        "settings": AdjudicationConfig().model_dump(mode="json"),
        "service_policy": SERVICE_POLICY,
        "metrics": [
            "strict coverage/accuracy/joint exact on fixed denominator",
            "provisional delivery separately",
            "actual unique branch requests and known/unknown usage",
            "strict-vs-reliable within each mode",
            "self-vs-reviewer within each controller",
        ],
        "stop": "First 429/fatal HTTP error, 3 service errors in last 5 completed receipts globally, wall/call/token budgets; sticky stop; no site rotation or selective rerun; unknown inflight blocks automatic recovery.",
        "limitations": "One previously observed development document and a predeclared hypothesis subset; one run; fresh assessment replies; fixed branch order partly reverses policy order across roles but does not eliminate service or generation confounding; no held-out or causal efficacy claim; requested model alias not independently authenticated.",
    }
    output.mkdir(parents=True)
    (output / "dataset").mkdir()
    for name in ("inputs.jsonl", "manifest.json"):
        shutil.copy2(dataset / name, output / "dataset" / name)
    for name in plan["sources"]:
        target = output / "code" / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(name, target)
    atomic_json(output / "plan.json", plan)
    atomic_json(
        output / "prepared.json",
        {"plan_sha256": digest(output / "plan.json"), "api_calls": 0},
    )
    return plan


def validate_plan(dataset, output, public_provider):
    prepared = json.loads((output / "prepared.json").read_text(encoding="utf-8"))
    if digest(output / "plan.json") != prepared["plan_sha256"]:
        raise ValueError("frozen plan differs from preparation receipt")
    plan = json.loads((output / "plan.json").read_text(encoding="utf-8"))
    if (
        plan["schema_version"] != "frozen-controller-pilot/v1"
        or plan["provider"] != public_provider
    ):
        raise ValueError("frozen pilot/provider differs")
    if sources() != plan["sources"]:
        raise ValueError("frozen source differs")
    for name, sha in plan["sources"].items():
        if digest(output / "code" / name) != sha:
            raise ValueError("frozen code snapshot differs")
    for name, field in (
        ("inputs.jsonl", "inputs_sha256"),
        ("manifest.json", "manifest_sha256"),
    ):
        if (
            digest(dataset / name) != plan[field]
            or digest(output / "dataset" / name) != plan[field]
        ):
            raise ValueError("frozen dataset differs")
    task_ids = set(plan["case_ids"])
    tasks = [
        t for t in read_inputs(output / "dataset/inputs.jsonl") if t.case_id in task_ids
    ]
    if [t.case_id for t in tasks] != plan["case_ids"] or fingerprint(
        [t.model_dump(mode="json") for t in tasks]
    ) != plan["selected_inputs_sha256"]:
        raise ValueError("frozen cohort differs")
    if plan["service_policy"] != SERVICE_POLICY:
        raise ValueError("frozen service policy differs")
    return plan


class ProgressProvider:
    def __init__(self, provider):
        self.provider, self.calls = provider, 0

    def complete(self, messages, **kwargs):
        self.calls += 1
        print(
            json.dumps(
                {"kind": "request_start", "invocations_this_process": self.calls}
            ),
            flush=True,
        )
        try:
            reply = self.provider.complete(messages, **kwargs)
        except ProviderError as exc:
            print(json.dumps({"kind": "provider_error", "code": exc.code}), flush=True)
            raise
        print(
            json.dumps(
                {"kind": "request_returned", "invocations_this_process": self.calls}
            ),
            flush=True,
        )
        return reply


def execute(dataset, output, provider, public_provider, *, resume=False):
    with writer_lock(output / "plan.lock"):
        plan = validate_plan(dataset, output, public_provider)
        plan_hash = digest(output / "plan.json")
        if (output / "collection.json").exists():
            previous = json.loads((output / "collection.json").read_text())
            if previous["plan_sha256"] != plan_hash:
                raise ValueError("frozen plan changed after collection began")
            if previous["status"] not in {"running", "interrupted"}:
                raise ValueError("terminal pilot cannot be rerun")
            if not resume:
                raise ValueError("prior collection requires explicit recovery")
        elif resume:
            raise ValueError("missing prior collection record")
        record = {"plan_sha256": plan_hash, "status": "running", "reason": None}
        atomic_json(output / "collection.json", record)
        try:
            result = run_durable(
                output / "dataset/inputs.jsonl",
                output / "run",
                provider=provider,
                public_provider=public_provider,
                config=RunConfig(**plan["config_per_arm"]),
                settings=AdjudicationConfig.model_validate(plan["settings"]),
                document_ids=tuple(plan["document_ids"]),
                case_ids=plan["case_ids"],
                comparison_order=plan["order"],
                controller="compare",
                resume=resume,
            )
            record.update(status=result["status"], reason=result["reason"])
        except BaseException:
            record.update(status="interrupted", reason="EXECUTION_INTERRUPTED")
            raise
        finally:
            atomic_json(output / "collection.json", record)
        validate_plan(dataset, output, public_provider)
        if digest(output / "plan.json") != plan_hash:
            raise ValueError("plan changed during collection")
        from eval.contract_nli.analyze_durable import analyze_durable

        report = analyze_durable(dataset, output / "run", output / "analysis")
        summary = {
            "schema_version": "controller-pilot-result/v1",
            "plan_sha256": plan_hash,
            "collection": record,
            "audit": report,
            "limitations": plan["limitations"],
        }
        atomic_json(output / "result.json", summary)
        return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--prepare", action="store_true")
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--document-id", default="13")
    parser.add_argument("--count", type=int, default=6)
    parser.add_argument("--env-file", type=Path, default=Path(".env"))
    parser.add_argument("--site", type=int, required=True)
    parser.add_argument("--model", required=True)
    args = parser.parse_args()
    provider = ProviderConfig.from_env(args.env_file, site=args.site, model=args.model)
    if args.prepare:
        plan = prepare(
            args.dataset,
            args.output,
            provider.public(),
            document_id=args.document_id,
            count=args.count,
        )
        print(
            json.dumps(
                {
                    "prepared": True,
                    "cases": len(plan["case_ids"]),
                    "order": plan["order"],
                    "api_calls": 0,
                },
                indent=2,
            )
        )
        return 0
    result = execute(
        args.dataset,
        args.output,
        ProgressProvider(ChatProvider(provider)),
        provider.public(),
        resume=args.resume,
    )
    print(
        json.dumps(
            {
                "status": result["collection"]["status"],
                "accounting": result["audit"]["accounting"],
                "paired_comparison_complete": result["audit"][
                    "paired_comparison_complete"
                ],
            },
            indent=2,
        )
    )
    return 0 if result["collection"]["status"] == "finished" else 2


if __name__ == "__main__":
    raise SystemExit(main())
