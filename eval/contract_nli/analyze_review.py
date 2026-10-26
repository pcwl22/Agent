"""Independent evaluation of frozen reviewer/self-review experiments and revisions."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from app.verification.baseline import digest, read_inputs
from app.verification.models import GoldLabel, VerificationDecision
from eval.contract_nli.analyze_run import analyze
from eval.contract_nli.prepare import write_json
from eval.contract_nli.retrieval_audit import (
    audit,
    case_diagnostic,
    summarize,
    trace_coverage,
)
from eval.contract_nli.score import read_jsonl
from eval.contract_nli.scoring import score_predictions


def validate_stages(task, event, mode):
    stages = event.get("stages", [])
    # An outer runner failure can lack nested traces; do not remove its denominator.
    if not stages:
        if event["decision"]["status"] != "failed":
            raise ValueError("successful review missing stages")
        return None
    if len(stages) not in {1, 2} or stages[0]["role"] != "investigator":
        raise ValueError("unexpected stage sequence")
    if len(stages) == 2 and stages[1]["role"] != mode:
        raise ValueError("followup role mismatch")
    first, last = stages[0]["event"], stages[-1]["event"]
    if (
        first["decision"] != event["initial_decision"]
        or last["decision"] != event["decision"]
    ):
        raise ValueError("initial or final stage decision differs")
    if event["attempts"] != [a for s in stages for a in s["event"]["attempts"]]:
        raise ValueError("stage model attempts differ")
    for key in ("model_calls", "reserved_tokens", "steps", "parameter_repairs"):
        if event[key] != sum(s["event"][key] for s in stages):
            raise ValueError("stage budgets differ")
    if (
        event["tool_calls"] != last["tool_calls"]
        or event["tool_events"] != last["tool_events"]
    ):
        raise ValueError("combined tool ledger differs")
    if len(stages) == 2 and (
        last["inherited_tool_calls"] != len(first["tool_calls"])
        or last["tool_calls"][: len(first["tool_calls"])] != first["tool_calls"]
    ):
        raise ValueError("handoff tool prefix differs")
    for stage in stages:
        row = stage["event"]
        if (row["case_id"], row["document_id"], row["document_sha256"]) != (
            task.case_id,
            task.document_id,
            task.document_sha256,
        ):
            raise ValueError("stage source identity differs")
        VerificationDecision.model_validate(row["decision"]).check_input(task)
        trace_coverage(task, row, "single-agent-tools")
    return first


def analyze_reviews(dataset: Path, experiment: Path, output: Path):
    if output.exists():
        raise ValueError("analysis output exists; choose a new directory")
    protocol = json.loads((experiment / "protocol.json").read_text(encoding="utf-8"))
    experiment_record = json.loads(
        (experiment / "experiment.json").read_text(encoding="utf-8")
    )
    if experiment_record["status"] not in {"finished", "stopped"}:
        raise ValueError("comparison is still running")
    if digest(experiment / "protocol.json") != experiment_record["protocol_sha256"]:
        raise ValueError("protocol hash mismatch")
    if protocol["source_inputs_sha256"] != digest(dataset / "inputs.jsonl"):
        raise ValueError("comparison source mismatch")
    modes = [r["mode"] for r in experiment_record["runs"]]
    if modes != protocol["order"][: len(modes)] or not modes:
        raise ValueError("invalid or empty comparison order")
    if experiment_record["unrun_modes"] != protocol["order"][len(modes) :]:
        raise ValueError("unrun arm inventory mismatch")
    results = {}
    for entry in experiment_record["runs"]:
        mode = entry["mode"]
        run = experiment / mode
        manifest = json.loads((run / "manifest.json").read_text(encoding="utf-8"))
        if digest(run / "manifest.json") != entry["manifest_sha256"]:
            raise ValueError("comparison manifest changed")
        if (
            manifest["execution_profile"] != protocol["profiles"][mode]
            or manifest["config"] != protocol["config"]
            or manifest["provider"] != protocol["provider"]
        ):
            raise ValueError("execution differs from frozen protocol")
        for name, expected in protocol["inference_sources"].items():
            if digest(run / "code/app/verification" / name) != expected:
                raise ValueError("inference snapshot differs from protocol")
        tasks = read_inputs(run / "inputs.jsonl")
        if [t.case_id for t in tasks] != protocol["case_ids"]:
            raise ValueError("case selection differs from protocol")
        final = analyze(dataset, run, output / f"{mode}-score")
        evidence = audit(dataset, output / f"{mode}-evidence", run_dir=run)
        gold_map = {
            r["case_id"]: GoldLabel.model_validate(r)
            for r in read_jsonl(dataset / "gold.jsonl")
        }
        gold = [gold_map[t.case_id] for t in tasks]
        task_map = {t.case_id: t for t in tasks}
        initial_predictions, initial_evidence, transitions = [], [], []
        events = read_jsonl(run / "events.jsonl")
        stage_calls = {"initial": 0, "followup": 0}
        missing_traces = []
        for event in events:
            task = task_map[event["case_id"]]
            first = validate_stages(task, event, mode)
            if first is None:
                missing_traces.append(task.case_id)
                continue
            initial_predictions.append(first["decision"])
            returned, submitted, chars, calls, unused = trace_coverage(
                task, first, "single-agent-tools"
            )
            initial_evidence.append(
                case_diagnostic(
                    task,
                    gold_map[task.case_id],
                    returned,
                    submitted,
                    chars,
                    decision=VerificationDecision.model_validate(first["decision"]),
                    tool_calls=calls,
                    unsubmitted=unused,
                )
            )
            stage_calls["initial"] += first["model_calls"]
            stage_calls["followup"] += event["model_calls"] - first["model_calls"]
            transitions.append(
                {
                    "case_id": task.case_id,
                    "initial": first["decision"],
                    "final": event["decision"],
                    "followup_model_calls": event["model_calls"] - first["model_calls"],
                    "new_tool_calls": len(event["tool_calls"])
                    - len(first["tool_calls"]),
                    "followup_skipped": event["followup_skipped"],
                }
            )
        initial = score_predictions(tasks, gold, initial_predictions)
        write_json(output / f"{mode}-initial-score.json", initial)
        initial_rows = {r["case_id"]: r for r in initial["cases"]}
        final_score = json.loads(
            (output / f"{mode}-score/score.json").read_text(encoding="utf-8")
        )
        final_rows = {r["case_id"]: r for r in final_score["cases"]}
        for row in transitions:
            before, after = initial_rows[row["case_id"]], final_rows[row["case_id"]]
            row.update(
                initial_label_correct=before["label_correct"],
                final_label_correct=after["label_correct"],
                initial_joint_exact=before["joint_exact"],
                final_joint_exact=after["joint_exact"],
                initial_evidence=before["evidence"],
                final_evidence=after["evidence"],
            )
        results[mode] = {
            "initial_metrics": initial["metrics"],
            "final": final,
            "initial_evidence": summarize(initial_evidence)
            if initial_evidence
            else None,
            "final_evidence": evidence["metrics"],
            "stage_model_calls": stage_calls,
            "missing_stage_traces": missing_traces,
            "transitions": transitions,
        }
    summary = {
        "schema_version": "contract-review-analysis/v1",
        "protocol_sha256": digest(experiment / "protocol.json"),
        "experiment_sha256": digest(experiment / "experiment.json"),
        "analysis_source_sha256": digest(Path(__file__)),
        "case_ids": protocol["case_ids"],
        "unrun_modes": experiment_record["unrun_modes"],
        "results": results,
        "limitations": [
            "Small partial-document development smoke; no generalization/multi-agent superiority claim.",
            "Reviewer role and context both change; initial drafts are independently generated, not paired identical drafts.",
            "Equal budget ceilings do not mean equal actual calls, tokens or latency.",
            "No blind investigation, arbitration or persistent recovery implemented in this prototype.",
        ],
    }
    write_json(output / "summary.json", summary)
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, required=True)
    parser.add_argument("--experiment", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    summary = analyze_reviews(args.dataset, args.experiment, args.output)
    print(
        json.dumps(
            {
                mode: {
                    "initial_metrics": r["initial_metrics"],
                    "final_metrics": r["final"]["metrics"],
                    "stage_calls": r["stage_model_calls"],
                }
                for mode, r in summary["results"].items()
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
