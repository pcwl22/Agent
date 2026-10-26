"""Frozen input-only public pilot; native chain audit before evaluator-owned gold."""

import argparse
import json
import shutil
import sqlite3
import time
from itertools import pairwise
from pathlib import Path

from app.verification.baseline import digest, read_inputs
from app.verification.controller_comparison import circuit_trigger
from app.verification.durable_runner import atomic_json
from app.verification.models import VerificationInput
from app.verification.tools import DocumentTools, ToolLimits
from eval.contract_nli.analyze_durable import require
from eval.contract_nli.retrieval_audit import trace_coverage
from scripts import probe_direct_action_chain as chain
from scripts.check_direct_provider import load
from scripts.verification_model_scope import policy as model_policy
from scripts.verification_model_scope import rejection as model_rejection

VERSION = "coordinate-contract-development-pilot/v1"
PROTOCOL = "source-staged-coordinates-v1"
FATAL = {
    "RATE_LIMIT_CIRCUIT_OPEN",
    "SERVICE_ERROR_CIRCUIT_OPEN",
    "CREDENTIAL_ECHO",
    "HTTP_400",
    "HTTP_401",
    "HTTP_402",
    "HTTP_403",
    "HTTP_404",
    "HTTP_422",
}


def prepare(
    dataset,
    root,
    profile,
    *,
    document_id="13",
    count=6,
    initial_protocol=PROTOCOL,
    candidate_scope=None,
):
    if candidate_scope is not None:
        require(
            candidate_scope == model_policy(profile.model), "candidate scope differs"
        )
    require(
        initial_protocol in {PROTOCOL, "controller-covered-v1"},
        "unsupported pilot protocol",
    )
    require(not root.exists(), "choose a fresh pilot directory")
    require(type(count) is int and 1 <= count <= 6, "pilot count must be 1..6")
    manifest = chain.read(dataset / "manifest.json")
    require(manifest["split"] == "dev", "development split required")
    require(
        digest(dataset / "inputs.jsonl") == manifest["inputs_sha256"],
        "input hash differs",
    )
    # The manifest supplies the expected gold hash. Gold content is not opened here.
    tasks = [
        t for t in read_inputs(dataset / "inputs.jsonl") if t.document_id == document_id
    ][:count]
    require(len(tasks) == count, "insufficient document cases")
    require(len({t.document_sha256 for t in tasks}) == 1, "document text differs")
    root.mkdir(parents=True)
    rows = []
    public = chain.make_provider(profile, initial_protocol).public()
    for index, task in enumerate(tasks):
        name = f"case-{index:02d}"
        chain.prepare(
            root / name,
            public,
            initial_protocol=initial_protocol,
            verification_task=task,
            candidate_scope=candidate_scope,
        )
        rows.append(
            {
                "name": name,
                "case_id": task.case_id,
                "plan_sha256": digest(root / name / "plan.json"),
            }
        )
    source = Path(__file__).resolve()
    shutil.copy2(source, root / "runner.py")
    plan = {
        "schema_version": VERSION,
        "provider": public,
        "initial_protocol": initial_protocol,
        "dataset": str(dataset.resolve()),
        "dataset_manifest_sha256": digest(dataset / "manifest.json"),
        "inputs_sha256": manifest["inputs_sha256"],
        "gold_sha256": manifest["gold_sha256"],
        "document_id": document_id,
        "document_characters": len(tasks[0].text),
        "selection": "First N cases for the fixed previously observed development document, in prepared input order, without reading gold or selecting observed errors.",
        "order": rows,
        "runner_sha256": digest(source),
        "max_inference_calls": 6 * count,
        "max_seconds": 300 * count,
        "between_case_seconds": 10,
        "stop": "Sequential, one attempt, first429/fatal HTTP/credential echo or 3 service errors in the last5 completed receipts stops later cases. Unknown interruption never resumes or resends. Per-case deadlines fit the remaining batch budget before admission.",
        "limitations": "One previously observed development document; fixed source-order cohort, no holdout or comparative gain. Default application protocol unchanged. No reviewer/adjudicator calls or multi-Agent effect claim.",
    }
    if candidate_scope is not None:
        plan["candidate_scope"] = candidate_scope
    atomic_json(root / "plan.json", plan)
    atomic_json(
        root / "prepared.json",
        {"plan_sha256": digest(root / "plan.json"), "api_calls": 0},
    )
    return plan


def validate(root, *, current=False):
    plan = chain.read(root / "plan.json")
    require(plan["schema_version"] == VERSION, "unknown pilot version")
    require(
        digest(root / "plan.json") == chain.read(root / "prepared.json")["plan_sha256"],
        "pilot plan changed",
    )
    require(
        digest(root / "runner.py") == plan["runner_sha256"], "frozen runner changed"
    )
    if current:
        require(
            digest(Path(__file__)) == plan["runner_sha256"], "current runner changed"
        )
    dataset = Path(plan["dataset"])
    require(
        digest(dataset / "manifest.json") == plan["dataset_manifest_sha256"],
        "manifest changed",
    )
    require(digest(dataset / "inputs.jsonl") == plan["inputs_sha256"], "inputs changed")
    expected = [
        t
        for t in read_inputs(dataset / "inputs.jsonl")
        if t.document_id == plan["document_id"]
    ][: len(plan["order"])]
    for row, task in zip(plan["order"], expected, strict=True):
        item = chain.validate(root / row["name"], current=current)
        require(
            digest(root / row["name"] / "plan.json") == row["plan_sha256"],
            "case plan changed",
        )
        require(
            item["task"] == task.model_dump(mode="json")
            and row["case_id"] == task.case_id,
            "input selection differs",
        )
        require(
            item["provider"] == plan["provider"]
            and item["initial_protocol"] == plan["initial_protocol"],
            "case provider/protocol differs",
        )
        require(
            item["config"]["max_calls"] == 6 and item["config"]["max_seconds"] == 300,
            "case budget differs",
        )
    return plan


def records(root):
    with sqlite3.connect(
        (root / "journal.sqlite3").resolve().as_uri() + "?mode=ro", uri=True
    ) as db:
        event = json.loads(db.execute("SELECT event FROM cases").fetchone()[0])
        receipts = [
            (t, json.loads(r))
            for t, r in db.execute(
                "SELECT sent_at,receipt FROM requests WHERE state='done' ORDER BY sent_at,rowid"
            )
        ]
    return event, receipts


def batch_stop(reason, collection_reason, receipts):
    for code in (collection_reason, reason):
        if code in FATAL:
            return code
    return (
        "SERVICE_ERROR_CIRCUIT_OPEN"
        if circuit_trigger([r for _, r in receipts])
        else None
    )


def execute(root, profile):
    with chain.writer_lock(root / "writer.lock"):
        plan = validate(root, current=True)
        require(
            chain.make_provider(profile, plan["initial_protocol"]).public()
            == plan["provider"],
            "profile changed",
        )
        require(
            not (root / "collection.json").exists(),
            "pilot already started; never resend",
        )
        state = {
            "status": "running",
            "plan_sha256": digest(root / "plan.json"),
            "results": [],
            "stop": None,
        }
        atomic_json(root / "collection.json", state)
        start = time.monotonic()
        receipts = []
        try:
            for row in plan["order"]:
                if state["results"]:
                    time.sleep(plan["between_case_seconds"])
                if time.monotonic() - start + 240 > plan["max_seconds"]:
                    state["stop"] = "BATCH_DEADLINE_ADMISSION"
                    break
                print(
                    json.dumps({"case_id": row["case_id"], "phase": "start"}),
                    flush=True,
                )
                result = chain.execute(root / row["name"], profile)
                _, observed = records(root / row["name"])
                receipts.extend(observed)
                state["results"].append(
                    {"name": row["name"], "case_id": row["case_id"], "audit": result}
                )
                state["stop"] = batch_stop(
                    result["reason"],
                    chain.read(root / row["name"] / "collection.json")["reason"],
                    receipts,
                )
                atomic_json(root / "collection.json", state)
                print(
                    json.dumps(
                        {
                            "case_id": row["case_id"],
                            "status": result["decision_status"],
                            "calls": result["accounting"]["recorded_requests"],
                            "stop": state["stop"],
                        }
                    ),
                    flush=True,
                )
                if state["stop"]:
                    break
            state["status"] = "stopped" if state["stop"] else "finished"
        except BaseException:
            state.update(status="interrupted", stop="EXECUTION_INTERRUPTED")
            raise
        finally:
            state["elapsed_seconds"] = time.monotonic() - start
            state["unrun_case_ids"] = [
                r["case_id"] for r in plan["order"][len(state["results"]) :]
            ]
            atomic_json(root / "collection.json", state)
    return state


def audit(root, output):
    require(not output.exists(), "choose a fresh audit directory")
    plan = validate(root)
    state = chain.read(root / "collection.json")
    require(
        state["plan_sha256"] == digest(root / "plan.json"), "collection binding changed"
    )
    require(
        state["status"] in {"finished", "stopped"},
        "interrupted collection cannot be scored",
    )
    require(
        bool(state["stop"]) == (state["status"] == "stopped"), "stop status differs"
    )
    require(
        state["unrun_case_ids"]
        == [r["case_id"] for r in plan["order"][len(state["results"]) :]],
        "unrun cohort differs",
    )
    output.mkdir()
    predictions, diagnostics, receipts, audits = [], [], [], []
    for index, stored in enumerate(state["results"]):
        row = plan["order"][index]
        require(
            stored["name"] == row["name"] and stored["case_id"] == row["case_id"],
            "case order differs",
        )
        case_root = root / row["name"]
        result = chain.audit(case_root, output / row["name"])
        require(
            result
            == stored["audit"]
            == chain.read(case_root / "analysis/summary.json"),
            "independent chain audit differs",
        )
        audits.append(result)
        event, observed = records(case_root)
        if receipts and observed:
            require(
                observed[0][0]
                - (receipts[-1][0] + receipts[-1][1]["duration_ms"] / 1000)
                >= plan["between_case_seconds"] - 0.1,
                "case interval differs",
            )
        receipts.extend(observed)
        stop = batch_stop(
            result["reason"],
            chain.read(case_root / "collection.json")["reason"],
            receipts,
        )
        if index < len(state["results"]) - 1:
            require(stop is None, "continued after service stop")
        elif state["stop"] != "BATCH_DEADLINE_ADMISSION":
            require(stop == state["stop"], "batch stop differs")
        predictions.append(event["decision"])
        task = VerificationInput.model_validate(
            chain.read(case_root / "plan.json")["task"]
        )
        session = DocumentTools(
            task,
            ToolLimits.model_validate(
                chain.read(case_root / "plan.json")["settings"]["tools"]
            ),
        )
        for call in event["tool_calls"]:
            session.execute(call["request"])
        diagnostics.append(
            {
                "case_id": row["case_id"],
                "decision": event["decision"],
                "chain_gate_passed": result["chain_gate_passed"],
                "full_source_coverage": session.has_observed_full_document,
                "tool_requests": [c["request"] for c in event["tool_calls"]],
                "citation_position_checks": event.get("citation_position_checks", []),
                **(
                    {
                        "source_preparation_policy": event["source_preparation"][
                            "controller_source_view"
                        ]["policy"]
                        if event.get("source_preparation")
                        else None,
                        "submitted_source_characters": trace_coverage(
                            task,
                            event,
                            "single-agent-tools",
                            require_citation_view=True,
                        )[2],
                        "native_rejections": [
                            p
                            for f in (case_root / "wire").glob("*.events.json")
                            for p in chain.read(f)
                            if p["event"] == "native_rejected"
                        ],
                    }
                    if plan["initial_protocol"] == "controller-covered-v1"
                    else {}
                ),
            }
        )
    require(
        len(receipts) <= plan["max_inference_calls"], "batch request budget exceeded"
    )
    require(
        all(b[0] - a[0] >= 9.9 for a, b in pairwise(receipts)),
        "request spacing differs",
    )
    require(
        state["elapsed_seconds"] <= plan["max_seconds"] + 60, "batch deadline exceeded"
    )
    # Only now is evaluator-owned gold opened, after all chain audits and stop checks.
    from app.verification.models import GoldLabel
    from eval.contract_nli.score import read_jsonl
    from eval.contract_nli.scoring import score_predictions

    dataset = Path(plan["dataset"])
    require(digest(dataset / "gold.jsonl") == plan["gold_sha256"], "gold changed")
    tasks = [
        VerificationInput.model_validate(
            chain.read(root / r["name"] / "plan.json")["task"]
        )
        for r in plan["order"]
    ]
    ids = {t.case_id for t in tasks}
    gold = [
        GoldLabel.model_validate(g)
        for g in read_jsonl(dataset / "gold.jsonl")
        if g["case_id"] in ids
    ]
    require(all(g.split == "dev" for g in gold), "gold split differs")
    score = score_predictions(tasks, gold, predictions)
    totals = {
        k: sum(a["accounting"][k] or 0 for a in audits)
        for k in (
            "recorded_requests",
            "known_usage_requests",
            "unknown_usage_requests",
            "unknown_inflight",
            "known_prompt_tokens",
            "known_completion_tokens",
        )
    }
    summary = {
        "schema_version": VERSION + "/audit",
        "plan_sha256": digest(root / "plan.json"),
        "status": state["status"],
        "stop": state["stop"],
        "planned_cases": len(tasks),
        "collected_cases": len(audits),
        "unrun_case_ids": state["unrun_case_ids"],
        "accounting": totals,
        "metadata_calls": 0,
        "amount": None,
        "protocol_completed": sum(a["chain_gate_passed"] for a in audits),
        "full_source_coverage_cases": sum(
            d["full_source_coverage"] for d in diagnostics
        ),
        "metrics": score["metrics"],
        "role_effect_evaluation_available": False,
        "api_calls_in_audit": 0,
        "limitations": plan["limitations"],
    }
    atomic_json(output / "predictions.json", predictions)
    atomic_json(output / "diagnostics.json", diagnostics)
    atomic_json(output / "score.json", score)
    atomic_json(output / "summary.json", summary)
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("prepare", "execute", "audit"))
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--env-file", type=Path)
    parser.add_argument(
        "--dataset",
        type=Path,
        default=Path("data/external/contract_nli/prepared-v1/dev"),
    )
    parser.add_argument("--audit-output", type=Path)
    parser.add_argument(
        "--initial-protocol",
        choices=(PROTOCOL, "controller-covered-v1"),
        default=PROTOCOL,
    )
    args = parser.parse_args()
    if args.phase == "audit":
        require(args.audit_output is not None, "audit output required")
        result = audit(args.output, args.audit_output)
    else:
        require(args.env_file is not None, "isolated profile required")
        profile, _ = load(args.env_file)
        require(profile is not None, "profile unavailable")
        try:
            candidate_scope = model_policy(profile.model)
        except ValueError:
            print(json.dumps(model_rejection()))
            return 2
        if args.phase == "prepare":
            plan = prepare(
                args.dataset,
                args.output,
                profile,
                initial_protocol=args.initial_protocol,
                candidate_scope=candidate_scope,
            )
            result = {
                "prepared_cases": len(plan["order"]),
                "max_inference_calls": plan["max_inference_calls"],
                "api_calls": 0,
            }
        else:
            state = execute(args.output, profile)
            result = {
                "status": state["status"],
                "stop": state["stop"],
                "collected_cases": len(state["results"]),
            }
    print(json.dumps(result, ensure_ascii=False), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
