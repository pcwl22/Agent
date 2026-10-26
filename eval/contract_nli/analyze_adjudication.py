"""Evaluate paired branches, adjudication gates and actual vs attributed API usage."""

import argparse
import json
from pathlib import Path

from app.verification.adjudication import (
    event_hash,
    protocol_module,
)
from app.verification.baseline import digest, read_inputs, unique_json
from app.verification.models import GoldLabel, VerificationDecision
from app.verification.review import reviewable
from app.verification.tools import DocumentTools, ToolLimits
from eval.contract_nli.analyze_run import analyze
from eval.contract_nli.prepare import write_json
from eval.contract_nli.retrieval_audit import audit, trace_coverage
from eval.contract_nli.revision_metrics import revision_metrics
from eval.contract_nli.score import read_jsonl
from eval.contract_nli.scoring import score_predictions


def validate_branch(task, event, initial, limits, version="v2", *, check_final=True):
    protocol = protocol_module(version)
    if event.get("initial_event_sha256") != event_hash(initial):
        raise ValueError("branch does not reference the exact shared initial event")
    if (
        event["initial_decision"] != initial["decision"]
        or event["reused_initial_model_calls"] != initial["model_calls"]
    ):
        raise ValueError("shared initial decision/usage differs")
    stages = event["stages"]
    if [s["role"] for s in stages] != ["assessment", "adjudication"][
        : len(stages)
    ] or len(stages) > 2:
        raise ValueError("invalid structured stage order")
    if event["attempts"] != [a for s in stages for a in s["event"]["attempts"]]:
        raise ValueError("branch attempts double-count initial or differ from stages")
    for key in ("model_calls", "reserved_tokens", "steps", "parameter_repairs"):
        if event[key] != sum(s["event"][key] for s in stages):
            raise ValueError("new-call accounting differs")
    draft = VerificationDecision.model_validate(initial["decision"])
    previous = initial
    assessment = None
    for stage in stages:
        row = stage["event"]
        if (row["case_id"], row["document_id"], row["document_sha256"]) != (
            task.case_id,
            task.document_id,
            task.document_sha256,
        ):
            raise ValueError("stage source identity differs")
        if (
            row["inherited_tool_calls"] != len(previous["tool_calls"])
            or row["tool_calls"][: len(previous["tool_calls"])]
            != previous["tool_calls"]
        ):
            raise ValueError("inherited tool ledger differs")
        trace_coverage(
            task,
            row,
            "single-agent-tools",
            require_citation_view=version in {"v5", "v5.1"},
        )
        output = row["protocol_output"]
        if output is not None:
            if (
                not row["attempts"]
                or json.loads(
                    row["attempts"][-1]["content"], object_pairs_hook=unique_json
                )
                != output
            ):
                raise ValueError("protocol output differs from raw response")
            session = DocumentTools(task, limits)
            for call in row["tool_calls"]:
                if (
                    session.execute(call["request"]).model_dump(mode="json")
                    != call["result"]
                ):
                    raise ValueError("tool replay differs")
            if stage["role"] == "assessment":
                assessment = protocol.Assessment.model_validate(output)
                decision, _ = protocol.finish_assessment(
                    assessment, task, session, initial=draft
                )
            else:
                if assessment is None:
                    raise ValueError("judge lacks valid assessment")
                decision, _ = protocol.finish_adjudication(
                    protocol.Adjudication.model_validate(output),
                    task,
                    session,
                    initial=draft,
                    assessment=assessment,
                )
            if decision.model_dump(mode="json") != row["decision"]:
                raise ValueError("protocol decision differs")
            if decision.status == "completed" and (
                not session.has_observed_source
                or not all(
                    c.valid
                    for c in session.check_span_visibility(decision.evidence_span_ids)
                )
            ):
                raise ValueError("completed output bypassed source visibility")
        elif row["decision"]["status"] == "completed":
            raise ValueError("completed stage lacks validated output")
        previous = row
    if (
        event["tool_calls"] != previous["tool_calls"]
        or event["tool_events"] != previous["tool_events"]
    ):
        raise ValueError("final tool ledger differs")
    if check_final and stages and event["decision"] != previous["decision"]:
        raise ValueError("final decision differs from last stage")
    complete = len(stages) == 2 and previous["protocol_output"] is not None
    if check_final and (
        event["adjudication_completed"] != complete
        or (not complete and event["decision"]["status"] == "completed")
    ):
        raise ValueError("unadjudicated draft presented as a completed decision")
    return assessment


def analyze_paired(dataset, experiment, output):
    if output.exists():
        raise ValueError("choose a new analysis directory")
    protocol = json.loads((experiment / "protocol.json").read_text(encoding="utf-8"))
    record = json.loads((experiment / "experiment.json").read_text(encoding="utf-8"))
    if (
        record["status"] not in {"finished", "stopped"}
        or digest(experiment / "protocol.json") != record["protocol_sha256"]
    ):
        raise ValueError("unfinished comparison or protocol mismatch")
    if digest(dataset / "inputs.jsonl") != protocol["source_inputs_sha256"]:
        raise ValueError("different source dataset")
    recovery_accounting = None
    if record.get("recovery_plan_sha256"):
        from eval.contract_nli.paired_recovery import validate_initial_recovery

        recovery_accounting = validate_initial_recovery(experiment, record)
    if "document_ids" in protocol:
        source_tasks = read_inputs(dataset / "inputs.jsonl")
        selected = [
            t.case_id for t in source_tasks if t.document_id in protocol["document_ids"]
        ]
        if selected != protocol["case_ids"]:
            raise ValueError("whole-document cohort is incomplete or reordered")
    modes = [r["mode"] for r in record["runs"]]
    if (
        not modes
        or modes != protocol["order"][: len(modes)]
        or record["unrun_modes"] != protocol["order"][len(modes) :]
    ):
        raise ValueError("invalid comparison order")
    results, initial_events = {}, {}
    for entry in record["runs"]:
        mode = entry["mode"]
        version = protocol["profiles"][mode]["prompt_version"].rsplit("-", 1)[-1]
        if mode != "initial" and version not in {"v2", "v3", "v4", "v5", "v5.1"}:
            raise ValueError(
                "use the archived v1 evaluator with archived v1 inference sources"
            )
        run = experiment / mode
        manifest = json.loads((run / "manifest.json").read_text(encoding="utf-8"))
        if digest(run / "manifest.json") != entry["manifest_sha256"]:
            raise ValueError("manifest changed")
        if (
            manifest["execution_profile"] != protocol["profiles"][mode]
            or manifest["config"] != protocol["config"]
            or manifest["provider"] != protocol["provider"]
        ):
            raise ValueError("run differs from frozen protocol")
        for name, expected in protocol["inference_sources"].items():
            if digest(run / "code/app/verification" / name) != expected:
                raise ValueError("inference source snapshot differs")
        tasks = read_inputs(run / "inputs.jsonl")
        if [t.case_id for t in tasks] != protocol["case_ids"]:
            raise ValueError("cohort differs")
        summary = analyze(dataset, run, output / f"{mode}-score")
        evidence = audit(dataset, output / f"{mode}-evidence", run_dir=run)
        events = read_jsonl(run / "events.jsonl")
        if manifest["calls"] != sum(len(e["attempts"]) for e in events):
            raise ValueError("actual model calls differ from manifest")
        results[mode] = {"summary": summary, "evidence": evidence["metrics"]}
        task_map = {t.case_id: t for t in tasks}
        gold = [
            GoldLabel.model_validate(r)
            for r in read_jsonl(dataset / "gold.jsonl")
            if r["case_id"] in task_map
        ]
        results[mode]["per_document_metrics"] = {
            doc: score_predictions(
                [t for t in tasks if t.document_id == doc],
                [g for g in gold if g.document_id == doc],
                [e["decision"] for e in events if e["document_id"] == doc],
            )["metrics"]
            for doc in dict.fromkeys(t.document_id for t in tasks)
        }
        if mode == "initial":
            if protocol["profiles"][mode]["prompt_version"] == "bound-initial-v5":
                from app.verification.bound_adjudication import INITIAL, finish_initial

                limits = ToolLimits.model_validate(
                    protocol["profiles"][mode]["settings"]["tools"]
                )
                for event in events:
                    task = task_map[event["case_id"]]
                    trace_coverage(
                        task, event, "single-agent-tools", require_citation_view=True
                    )
                    session = DocumentTools(task, limits)
                    for call in event["tool_calls"]:
                        if (
                            session.execute(call["request"]).model_dump(mode="json")
                            != call["result"]
                        ):
                            raise ValueError("initial tool replay differs")
                    raw = event.get("protocol_output")
                    if raw is not None:
                        if (
                            json.loads(
                                event["attempts"][-1]["content"],
                                object_pairs_hook=unique_json,
                            )
                            != raw
                        ):
                            raise ValueError("initial raw protocol differs")
                        decision, _ = finish_initial(
                            INITIAL.validate_python(raw), task, session
                        )
                        if decision.model_dump(mode="json") != event["decision"]:
                            raise ValueError("initial bound decision differs")
                    elif event["decision"]["status"] == "completed":
                        raise ValueError("initial completed without bound protocol")
            initial_events = {e["case_id"]: e for e in events}
            continue
        proposals, transitions = [], []
        limits = ToolLimits.model_validate(
            protocol["profiles"][mode]["settings"]["initial"]["tools"]
        )
        for event in events:
            initial = initial_events[event["case_id"]]
            report = validate_branch(
                task_map[event["case_id"]], event, initial, limits, version
            )
            if report is not None:
                proposals.append(event["stages"][0]["event"]["decision"])
            transitions.append(
                {
                    "case_id": event["case_id"],
                    "initial_event_sha256": event["initial_event_sha256"],
                    "initial": initial["decision"],
                    "initial_reviewable": reviewable(initial),
                    "assessment": report.model_dump(mode="json") if report else None,
                    **(
                        {
                            "controller_changes": protocol_module(
                                version
                            ).controller_changes(
                                VerificationDecision.model_validate(
                                    initial["decision"]
                                ),
                                report,
                            )
                        }
                        if version in {"v3", "v4"} and report is not None
                        else {}
                    ),
                    "adjudication": event["stages"][-1]["event"]["protocol_output"]
                    if event["adjudication_completed"]
                    else None,
                    "final": event["decision"],
                    "new_calls": event["model_calls"],
                    "attributed_calls_including_initial": initial["model_calls"]
                    + event["model_calls"],
                    "stage_calls": {
                        s["role"]: s["event"]["model_calls"] for s in event["stages"]
                    },
                    "stage_outcomes": [
                        {
                            "role": s["role"],
                            "status": s["event"]["decision"]["status"],
                            "stop_reason": s["event"]["decision"]["reason"]
                            if s["event"]["decision"]["status"] != "completed"
                            else None,
                        }
                        for s in event["stages"]
                    ],
                    "errors": [
                        a["error_code"] for a in event["attempts"] if a["error_code"]
                    ],
                }
            )
        proposal_score = score_predictions(tasks, gold, proposals)
        write_json(output / f"{mode}-proposals.json", proposal_score)
        results[mode].update(
            revision_metrics=revision_metrics(
                tasks,
                gold,
                [e["decision"] for e in initial_events.values()],
                [e["decision"] for e in events],
            ),
            proposal_metrics=proposal_score["metrics"],
            transitions=transitions,
            attributed_calls_including_initial=manifest["calls"]
            + sum(e["model_calls"] for e in initial_events.values()),
        )
    result = {
        "schema_version": "paired-adjudication-analysis/v1",
        "protocol_sha256": record["protocol_sha256"],
        "experiment_sha256": digest(experiment / "experiment.json"),
        "analysis_source_sha256": digest(Path(__file__)),
        "revision_metrics_source_sha256": digest(
            Path(__file__).with_name("revision_metrics.py")
        ),
        "case_ids": protocol["case_ids"],
        "unrun_modes": record["unrun_modes"],
        "results": results,
        "actual_model_calls": sum(r["calls"] for r in record["runs"]),
        "limitations": [
            "Development smoke cohort; not a held-out efficacy evaluation.",
            "Same initial event for both arms, but role and context change together and model responses may vary.",
            "Validation enforces structure, visibility and revision links, not semantic truth.",
            "Compact v3/v4 select whole candidates and record mechanical deltas; they do not reproduce v2 per-finding adjudication gates. V4 changes scope instructions and absence inspection capacity together.",
            "Shared initial cost counted once in actual usage, once per arm in attributed comparisons.",
        ],
    }
    write_json(output / "summary.json", result)
    if recovery_accounting is not None:
        result["recovery_accounting"] = recovery_accounting
        write_json(output / "summary.json", result)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, required=True)
    parser.add_argument("--experiment", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = analyze_paired(args.dataset, args.experiment, args.output)
    print(
        json.dumps(
            {
                m: {
                    "metrics": r["summary"]["metrics"],
                    "calls": r["summary"]["runtime"]["usage"]["attempts"],
                }
                for m, r in result["results"].items()
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
