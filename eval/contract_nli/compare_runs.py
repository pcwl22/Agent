"""Score a frozen sequential comparison and audit evidence access independently."""

import argparse
import json
from pathlib import Path

from app.verification.baseline import digest, read_inputs
from eval.contract_nli.analyze_run import analyze
from eval.contract_nli.prepare import write_json
from eval.contract_nli.retrieval_audit import audit


def validate_recovery(experiment, protocol, receipt, mode, manifest):
    """Verify the materialized view against immutable original and supplement records."""
    recovery = manifest.get("recovery")
    if recovery is None:
        return
    root = experiment / "recovery"
    plan_path = root / "plan.json"
    plan_hash = digest(plan_path)
    if plan_hash != recovery["plan_sha256"] or plan_hash != receipt.get(
        "recovery_plan_sha256"
    ):
        raise ValueError("recovery plan hash mismatch")
    plan = json.loads(plan_path.read_text(encoding="utf-8"))
    if plan["interrupted_mode"] != mode:
        raise ValueError("recovery mode mismatch")
    original = root / "original-interrupted"
    supplement = root / "supplement"
    if (
        digest(original / "manifest.json") != recovery["original_manifest_sha256"]
        or digest(supplement / "manifest.json")
        != recovery["supplement_manifest_sha256"]
    ):
        raise ValueError("recovery component manifest hash mismatch")
    for relative, expected in plan["source_hashes"].items():
        parts = Path(relative).parts
        if parts[0] == mode and digest(original.joinpath(*parts[1:])) != expected:
            raise ValueError("original recovery component changed")
    child = json.loads((supplement / "manifest.json").read_text(encoding="utf-8"))
    if (
        child["status"] != "finished"
        or child["config"] != plan["remaining_global_budget"]
    ):
        raise ValueError("supplement status or budget mismatch")
    if (
        child["provider"] != protocol["provider"]
        or child["execution_profile"] != protocol["profiles"][mode]
    ):
        raise ValueError("supplement provider/profile mismatch")
    for name, key in (
        ("inputs.jsonl", "selected_inputs_sha256"),
        ("events.jsonl", "events_sha256"),
        ("predictions.jsonl", "predictions_sha256"),
    ):
        if digest(supplement / name) != child[key]:
            raise ValueError("supplement artifact hash mismatch")
    for relative, expected in child["code"]["executed_sources"].items():
        if digest(supplement / "code" / relative) != expected:
            raise ValueError("supplement source snapshot mismatch")

    def records(path):
        return [
            json.loads(line)
            for line in path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]

    old = records(original / "events.jsonl")
    new = records(supplement / "events.jsonl")
    if [e["case_id"] for e in old] != plan["reused_case_ids"] or [
        e["case_id"] for e in new
    ] != plan["pending_case_ids"]:
        raise ValueError("recovery case allocation mismatch")
    if records(experiment / mode / "events.jsonl") != old + new:
        raise ValueError("merged events differ from recovery components")
    if records(experiment / mode / "predictions.jsonl") != [
        e["decision"] for e in old + new
    ]:
        raise ValueError("merged predictions differ from recovery components")
    if manifest["calls"] != sum(len(e["attempts"]) for e in old + new):
        raise ValueError("recorded recovery call count mismatch")


def compare(dataset: Path, experiment: Path, output: Path):
    if output.exists():
        raise ValueError("comparison analysis exists; choose a new ID")
    protocol = json.loads((experiment / "protocol.json").read_text(encoding="utf-8"))
    receipt = json.loads((experiment / "experiment.json").read_text(encoding="utf-8"))
    if receipt["status"] not in {"finished", "stopped"}:
        raise ValueError("experiment is still running")
    if digest(experiment / "protocol.json") != receipt["protocol_sha256"]:
        raise ValueError("protocol hash mismatch")
    expected_modes = protocol["order"]
    if expected_modes != ["full", "fixed", "agent"]:
        raise ValueError("unsupported comparison order")
    modes = [r["mode"] for r in receipt["runs"]]
    if modes != expected_modes[: len(modes)]:
        raise ValueError("strategy order mismatch")
    if receipt["status"] == "finished" and modes != expected_modes:
        raise ValueError("finished comparison missing strategies")
    if receipt["unrun_modes"] != expected_modes[len(modes) :]:
        raise ValueError("unrun strategy mismatch")
    if digest(dataset / "inputs.jsonl") != protocol["source_inputs_sha256"]:
        raise ValueError("dataset source differs from protocol")
    manifests = {}
    cohort_hashes = set()
    for record in receipt["runs"]:
        mode = record["mode"]
        run_dir = experiment / mode
        manifest_path = run_dir / "manifest.json"
        if digest(manifest_path) != record["manifest_sha256"]:
            raise ValueError("run manifest hash mismatch")
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        for key in ("config", "provider"):
            if manifest[key] != protocol[key]:
                raise ValueError(f"{key} differs from frozen protocol")
        if manifest["execution_profile"] != protocol["profiles"][mode]:
            raise ValueError("execution profile differs from frozen protocol")
        if [t.case_id for t in read_inputs(run_dir / "inputs.jsonl")] != protocol[
            "case_ids"
        ]:
            raise ValueError("case cohort differs from protocol")
        if manifest["document_ids"] != protocol["document_ids"]:
            raise ValueError("document cohort differs from protocol")
        cohort_hashes.add(manifest["selected_inputs_sha256"])
        for relative, expected in manifest["code"]["executed_sources"].items():
            if digest(run_dir / "code" / relative) != expected:
                raise ValueError("source snapshot hash mismatch")
        validate_recovery(experiment, protocol, receipt, mode, manifest)
        manifests[mode] = manifest
    if len(cohort_hashes) != 1:
        raise ValueError("comparison must contain one shared cohort")
    output.mkdir(parents=True)
    rows = []
    for mode in modes:
        scored = analyze(dataset, experiment / mode, output / (mode + "-score"))
        retrieval = audit(
            dataset, output / (mode + "-evidence"), run_dir=experiment / mode
        )
        manifest = manifests[mode]
        rows.append(
            {
                "mode": mode,
                "prompt_version": manifest["prompt_version"],
                "prompt_sha256": manifest["prompt_sha256"],
                "outcome": manifest["outcome"],
                "calls": manifest["calls"],
                "abort_code": manifest["abort_code"],
                "rate_limit_events": manifest["rate_limit_events"],
                "scoring": scored,
                "evidence_access": retrieval["metrics"],
                "evidence_audit_provenance": retrieval["provenance"],
            }
        )
    report = {
        "schema_version": "contract-verification-comparison-report/v1",
        "experiment_status": receipt["status"],
        "comparison_complete": modes == expected_modes,
        "documents": len(protocol["document_ids"]),
        "cases": len(protocol["case_ids"]),
        "provider": protocol["provider"],
        "config": protocol["config"],
        "protocol_sha256": digest(experiment / "protocol.json"),
        "experiment_sha256": digest(experiment / "experiment.json"),
        "analysis_source_sha256": digest(Path(__file__)),
        "selected_inputs_sha256": next(iter(cohort_hashes)),
        "unrun_modes": receipt["unrun_modes"],
        "strategies": rows,
        "note": "Development comparison, one sequential run per strategy, not held-out or a causal ablation. Shared cohort/model/output/context/global ceilings, different prompts and per-case call patterns. Failures/refusals stay in denominator. No significance or multi-agent benefit claim.",
    }
    write_json(output / "summary.json", report)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, required=True)
    parser.add_argument("--experiment", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    report = compare(args.dataset, args.experiment, args.output)
    print(
        json.dumps(
            {
                "complete": report["comparison_complete"],
                "cases": report["cases"],
                "strategies": [
                    {
                        "mode": r["mode"],
                        "calls": r["calls"],
                        "metrics": r["scoring"]["metrics"],
                        "evidence_access": r["evidence_access"],
                    }
                    for r in report["strategies"]
                ],
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
