"""Offline cross-audit of durable receipts, prompts, source tools and paired scores."""

import argparse
import hashlib
import json
import math
import shutil
import sqlite3
from collections import defaultdict
from itertools import pairwise
from pathlib import Path

from app.verification.adjudication import AdjudicationConfig, adjudication_profile
from app.verification.agent import AgentConfig
from app.verification.baseline import RunConfig, digest, read_inputs, unique_json
from app.verification.bound_adjudication import (
    INITIAL,
    finish_initial,
    initial_profile,
    system,
)
from app.verification.citation_output_adjudication import (
    ASSESS_INSTRUCTION,
    JUDGE_INSTRUCTION,
    role_system,
)
from app.verification.controller_comparison import SERVICE_POLICY, SPECS, validate_order
from app.verification.controller_comparison import VERSION as COMPARISON_VERSION
from app.verification.models import GoldLabel, VerificationDecision
from app.verification.reliable_adjudication import VERSION, Delivery, reliable_profile
from app.verification.request_journal import writer_lock
from app.verification.tools import DocumentTools
from eval.contract_nli.analyze_adjudication import validate_branch
from eval.contract_nli.prepare import write_json
from eval.contract_nli.retrieval_audit import trace_coverage
from eval.contract_nli.revision_metrics import revision_metrics
from eval.contract_nli.score import read_jsonl
from eval.contract_nli.scoring import score_predictions
from eval.contract_nli.validate_reliable import validate_reliable

ARMS = ("initial", "self", "reviewer")


def canonical_hash(value):
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False).encode()
    ).hexdigest()


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique_json)


def require(condition, message):
    if not condition:
        raise ValueError(message)


def number(value):
    return type(value) in (int, float) and math.isfinite(value) and value >= 0


def accounting(requests):
    done = [r for r in requests if r["state"] == "done"]
    usage = [
        r["payload"]["completion"]["usage"]
        for r in done
        if r["payload"]["kind"] == "completion"
    ]
    known = [
        u
        for u in usage
        if isinstance(u, dict)
        and all(
            type(u.get(k)) is int and u[k] >= 0
            for k in ("prompt_tokens", "completion_tokens")
        )
    ]
    return {
        "reservations": len(requests),
        "not_sent": sum(r["state"] == "reserved" for r in requests),
        "unknown_inflight": sum(r["state"] == "sent" for r in requests),
        "recorded_requests": len(done),
        "known_usage_requests": len(known),
        "unknown_usage_requests": len(done) - len(known),
        "known_prompt_tokens": sum(u["prompt_tokens"] for u in known)
        if known
        else None,
        "known_completion_tokens": sum(u["completion_tokens"] for u in known)
        if known
        else None,
        "unknown_inflight_usage": None,
    }


def validate_stage(
    task, event, requests, expected_system, limits, config, *, source_audit=None
):
    require(
        (event["case_id"], event["document_id"], event["document_sha256"])
        == (task.case_id, task.document_id, task.document_sha256),
        "stage input identity differs",
    )
    history = event["transcript"]
    require(
        history and history[0] == {"role": "system", "content": expected_system},
        "stage system prompt differs",
    )
    if source_audit is None:
        trace_coverage(task, event, "single-agent-tools", require_citation_view=True)
    else:
        source_audit(task, event, limits, config)
    session = DocumentTools(task, limits.tools)
    for call in event["tool_calls"]:
        require(
            session.execute(call["request"]).model_dump(mode="json") == call["result"],
            "tool replay differs",
        )
    require(
        [e.model_dump() for e in session.events] == event["tool_events"],
        "tool audit differs",
    )
    prefixes = {
        hashlib.sha256(
            json.dumps(history[:n], ensure_ascii=False).encode()
        ).hexdigest(): history[:n]
        for n in range(1, len(history) + 1)
    }
    done = [r for r in requests if r["state"] == "done"]
    require(
        len(done) == len(event["attempts"]) == event["model_calls"],
        "attempt/receipt count differs",
    )
    require(
        event["model_calls"] <= limits.max_model_calls
        and event["steps"] <= limits.max_steps,
        "stage call/step budget exceeded",
    )
    reserved = 0
    for attempt, row in zip(event["attempts"], done, strict=True):
        prompt = prefixes.get(attempt["messages_sha256"])
        require(prompt is not None, "request prompt cannot be reconstructed")
        estimate = len(json.dumps(prompt, ensure_ascii=False).encode()) + 512
        require(
            attempt["input_token_estimate"] == estimate
            and row["tokens"] == estimate + config.max_output_tokens,
            "request token reservation differs",
        )
        require(
            row["tokens"] <= config.context_token_limit,
            "request context budget exceeded",
        )
        require(
            row["request_hash"]
            == canonical_hash(
                {"messages": prompt, "max_output_tokens": config.max_output_tokens}
            ),
            "request fingerprint differs",
        )
        reserved += row["tokens"]
        payload = row["payload"]
        if payload["kind"] == "completion":
            reply = payload["completion"]
            require(
                all(
                    attempt.get(a) == reply[b]
                    for a, b in [
                        ("content", "content"),
                        ("usage", "usage"),
                        ("response_model", "model"),
                        ("response_id", "response_id"),
                        ("finish_reason", "finish_reason"),
                    ]
                ),
                "attempt differs from provider receipt",
            )
        else:
            require(
                attempt["error_code"] == payload["code"]
                and attempt.get("usage") is None
                and "content" not in attempt,
                "error attempt differs from receipt",
            )
    require(
        reserved == event["reserved_tokens"] and reserved <= limits.max_reserved_tokens,
        "stage token total differs",
    )
    return session


def analyze_durable(dataset, experiment, output):
    require(not output.exists(), "choose a new analysis directory")
    require((experiment / "writer.lock").is_file(), "missing writer lock")
    # The runner uses the same OS lock. Inspection cannot race an active recovery.
    with writer_lock(experiment / "writer.lock"):
        return _analyze(dataset, experiment, output)


def _analyze(dataset, experiment, output):
    protocol = read_json(experiment / "protocol.json")
    record = read_json(experiment / "experiment.json")
    require(
        protocol["schema_version"]
        in {"durable-paired/v2", "durable-paired/v3", "durable-paired/v4"},
        "unsupported durable protocol",
    )
    reliable = protocol["schema_version"] == "durable-paired/v3"
    comparison = protocol["schema_version"] == "durable-paired/v4"
    if comparison:
        arm_names = validate_order(protocol["order"])
        require(
            protocol.get("controller") == COMPARISON_VERSION,
            "comparison version differs",
        )
        require(protocol["service_policy"] == SERVICE_POLICY, "service policy differs")
        require(
            protocol["cohort_policy"]
            in {"complete-documents", "fixed-hypothesis-subset"},
            "unknown cohort policy",
        )
        specs = SPECS
    else:
        arm_names = ARMS
        specs = {a: ("reliable" if reliable else "strict", a) for a in ARMS}

    def is_reliable(arm):
        return arm != "initial" and specs[arm][0] == "reliable"

    if reliable:
        require(protocol.get("controller") == VERSION, "controller version differs")
    require(
        record["schema_version"] == "durable-paired-summary/v1"
        and record["status"] in {"finished", "stopped", "blocked", "interrupted"},
        "nonterminal summary",
    )
    require(
        record["protocol_sha256"] == digest(experiment / "protocol.json"),
        "protocol hash differs",
    )
    config = RunConfig(**protocol["config"])
    config.validate()
    require(
        config.concurrency == 1 and config.max_rate_limit_events == 1,
        "unsupported durable execution policy",
    )
    roles = {}
    for name in ("initial", "assessment", "adjudication"):
        raw = protocol["profiles"][arm_names[1]]["settings"][name]
        validated = AgentConfig.model_validate(raw)
        # Preserve serialized 240 versus 240.0 in the frozen prompt hash.
        roles[name] = validated.model_copy(
            update={k: v for k, v in raw.items() if k != "tools"}
        )
    settings = AdjudicationConfig(**roles)
    initial = initial_profile(settings.initial)
    require(
        protocol["profiles"]
        == {
            "initial": initial,
            **{
                a: reliable_profile(specs[a][1], settings, initial)
                if is_reliable(a)
                else adjudication_profile(specs[a][1], settings, "v5.1", initial)
                for a in arm_names[1:]
            },
        },
        "role profiles differ",
    )
    current = {p.name: digest(p) for p in Path("app/verification").glob("*.py")}
    require(protocol["sources"] == current, "use matching inference version for audit")
    for name, sha in protocol["sources"].items():
        require(
            digest(experiment / "code/app/verification" / name) == sha,
            "source snapshot differs",
        )
    require(
        digest(experiment / "code/requirements-verification.lock.txt")
        == protocol["runtime"]["lock_sha256"],
        "dependency snapshot differs",
    )
    source = read_json(dataset / "manifest.json")
    require(
        digest(dataset / "inputs.jsonl")
        == source["inputs_sha256"]
        == protocol["source_inputs_sha256"],
        "dataset input differs",
    )
    tasks = [
        t
        for t in read_inputs(dataset / "inputs.jsonl")
        if t.document_id in protocol["document_ids"]
    ]
    if comparison and protocol["cohort_policy"] == "fixed-hypothesis-subset":
        selected_ids = set(protocol["case_ids"])
        require(
            bool(selected_ids) and len(selected_ids) == len(protocol["case_ids"]),
            "empty or duplicate cohort",
        )
        tasks = [t for t in tasks if t.case_id in selected_ids]
    require(
        [t.case_id for t in tasks] == protocol["case_ids"]
        and canonical_hash([t.model_dump(mode="json") for t in tasks])
        == protocol["selected_inputs_sha256"],
        "cohort differs",
    )
    db = sqlite3.connect(
        (experiment / "journal.sqlite3").resolve().as_uri() + "?mode=ro", uri=True
    )
    db.row_factory = sqlite3.Row
    try:
        db.execute("BEGIN")
        meta = dict(db.execute("SELECT key,value FROM meta"))
        require(json.loads(meta["identity"]) == protocol, "database identity differs")
        arms = [
            dict(r) for r in db.execute("SELECT * FROM arms ORDER BY started,rowid")
        ]
        stages = [dict(r) for r in db.execute("SELECT * FROM stages")]
        requests = [
            dict(r)
            for r in db.execute(
                "SELECT rowid AS request_rowid,* FROM requests ORDER BY arm,case_id,stage,position"
            )
        ]
        cases = [dict(r) for r in db.execute("SELECT * FROM cases")]
    finally:
        db.close()
    require(
        [a["name"] for a in arms] == list(arm_names[: len(arms)]), "arm order differs"
    )
    arm_map = {a["name"]: a for a in arms}
    task_map = {t.case_id: t for t in tasks}
    stage_map = {}
    stage_limits = {}
    systems = {
        "initial": {"initial": system("initial")},
        **{
            a: {
                role: role_system(role, specs[a][1])
                for role in ("assessment", "adjudication")
            }
            for a in arm_names[1:]
        },
    }
    for stage in stages:
        key = stage["arm"], stage["case_id"], stage["stage"]
        require(
            stage["arm"] in arm_map
            and stage["case_id"] in task_map
            and stage["stage"]
            in {canonical_hash(s) for s in systems[stage["arm"]].values()},
            "unknown stage identity",
        )
        require(
            number(stage["started"])
            and stage["started"] >= arm_map[stage["arm"]]["started"],
            "stage timestamp differs",
        )
        stage_map[key] = stage
        role = next(
            role
            for role, prompt in systems[stage["arm"]].items()
            if canonical_hash(prompt) == stage["stage"]
        )
        stage_limits[key] = getattr(settings, role)
    grouped = defaultdict(list)
    for row in requests:
        key = row["arm"], row["case_id"], row["stage"]
        require(
            key in stage_map and row["state"] in {"reserved", "sent", "done"},
            "orphan or invalid request",
        )
        require(
            type(row["position"]) is int and row["position"] == len(grouped[key]),
            "request positions differ",
        )
        require(
            type(row["tokens"]) is int and row["tokens"] > 0,
            "invalid token reservation",
        )
        grouped[key].append(row)
        if row["state"] == "reserved":
            require(
                all(
                    row[k] is None
                    for k in (
                        "request_hash",
                        "sent_at",
                        "timeout",
                        "receipt",
                        "receipt_hash",
                    )
                ),
                "unsent request has a receipt",
            )
            continue
        require(
            number(row["sent_at"]) and row["sent_at"] >= stage_map[key]["started"],
            "request timestamp differs",
        )
        require(
            number(row["timeout"]) and 0 < row["timeout"] <= config.request_timeout,
            "invalid request timeout",
        )
        require(
            row["sent_at"] + row["timeout"]
            <= arm_map[row["arm"]]["started"] + config.max_seconds + 0.1,
            "request exceeds original run deadline",
        )
        require(
            row["sent_at"] + row["timeout"]
            <= stage_map[key]["started"] + stage_limits[key].max_seconds + 0.1,
            "request exceeds original stage deadline",
        )
        require(
            isinstance(row["request_hash"], str) and len(row["request_hash"]) == 64,
            "invalid request fingerprint",
        )
        if row["state"] == "sent":
            require(
                row["receipt"] is None and row["receipt_hash"] is None,
                "inflight request has a receipt",
            )
            continue
        row["payload"] = json.loads(row["receipt"], object_pairs_hook=unique_json)
        payload = row["payload"]
        require(
            canonical_hash(payload) == row["receipt_hash"]
            and payload["kind"] in {"completion", "error"},
            "receipt hash/type differs",
        )
        require(number(payload["duration_ms"]), "invalid request duration")
    for key, rows in grouped.items():
        require(
            len(rows) <= stage_limits[key].max_model_calls
            and sum(r["tokens"] for r in rows) <= stage_limits[key].max_reserved_tokens,
            "persisted stage budget exceeded",
        )
    require(
        sum(r["state"] != "done" for r in requests) <= 1,
        "multiple unfinished requests in single-writer run",
    )
    sent = sorted(
        [r for r in requests if r["state"] != "reserved"],
        key=lambda r: (r["sent_at"], r["request_rowid"]),
    )
    require(
        all(
            b["sent_at"] - a["sent_at"] >= config.min_request_interval - 0.05
            for a, b in pairwise(sent)
        ),
        "global request interval differs",
    )
    fatal = {"HTTP_400", "HTTP_401", "HTTP_402", "HTTP_403", "HTTP_404", "HTTP_422"}
    for i, row in enumerate(sent):
        require(
            row["state"] != "sent" or i == len(sent) - 1,
            "request sent after unknown inflight",
        )
        payload = row.get("payload", {})
        if payload.get("kind") == "error" and payload["code"] in fatal | {"HTTP_429"}:
            expected = (
                "RATE_LIMIT_CIRCUIT_OPEN"
                if payload["code"] == "HTTP_429"
                else payload["code"]
            )
            require(
                arm_map[row["arm"]]["abort"] == expected and i == len(sent) - 1,
                "provider abort did not stop requests",
            )
    if comparison:
        # Recompute the circuit independently from the frozen error names and receipts.
        history, trigger = [], None
        for i, row in enumerate(sent):
            payload = row.get("payload")
            if payload is None:
                continue
            code = payload.get("code", "")
            history.append(
                payload["kind"] == "error"
                and (
                    code in {"TIMEOUT", "CONNECTION_ERROR", "INVALID_PROVIDER_RESPONSE"}
                    or (
                        len(code) == 8
                        and code.startswith("HTTP_5")
                        and code[5:].isdigit()
                    )
                )
            )
            if sum(history[-5:]) >= 3:
                trigger = row
                require(
                    i == len(sent) - 1
                    and arm_map[row["arm"]]["abort"] == "SERVICE_ERROR_CIRCUIT_OPEN",
                    "service circuit failed to stop requests",
                )
                break
        require(
            bool(trigger)
            == any(a["abort"] == "SERVICE_ERROR_CIRCUIT_OPEN" for a in arms),
            "service circuit receipt evidence differs",
        )
    events = {a: {} for a in arm_names}
    for row in cases:
        require(
            row["arm"] in arm_map and row["case_id"] in task_map,
            "unknown terminal case",
        )
        event = json.loads(row["event"], object_pairs_hook=unique_json)
        require(canonical_hash(event) == row["event_hash"], "case receipt hash differs")
        require(event["case_id"] == row["case_id"], "terminal case identity differs")
        events[row["arm"]][row["case_id"]] = event
    full = []
    results = {}
    linked_requests = 0
    for arm in arm_names:
        selected = [t for t in tasks if t.case_id in events[arm]]
        require(
            [t.case_id for t in selected] == protocol["case_ids"][: len(selected)],
            "terminal cases are not a prefix",
        )
        if arm != "initial" and arm in arm_map:
            require(
                len(events[arm_names[arm_names.index(arm) - 1]]) == len(tasks),
                "later arm started before predecessor completed",
            )
        arm_requests = [r for r in requests if r["arm"] == arm]
        require(
            len(arm_requests) <= config.max_calls
            and sum(r["tokens"] for r in arm_requests) <= config.max_reserved_tokens,
            "persisted run budget exceeded",
        )
        missing = [t.case_id for t in tasks if t.case_id not in events[arm]]
        require(
            record["arms"][arm]
            == {"persisted_cases": len(selected), "unrun_case_ids": missing},
            "summary case coverage differs",
        )
        require(
            all(
                r["case_id"] in events[arm] or (missing and r["case_id"] == missing[0])
                for r in arm_requests
            ),
            "requests skipped an unfinished case",
        )
        ordered = [events[arm][t.case_id] for t in selected]
        require(
            read_jsonl(experiment / arm / "events.jsonl") == ordered,
            "exported events differ from database",
        )
        require(
            read_jsonl(experiment / arm / "predictions.jsonl")
            == [e["decision"] for e in ordered],
            "exported predictions differ from database",
        )
        for task, event in zip(selected, ordered, strict=True):
            rows = [r for r in arm_requests if r["case_id"] == task.case_id]
            require(
                not any(r["state"] == "sent" for r in rows),
                "terminal case has unknown request",
            )
            if arm == "initial":
                session = validate_stage(
                    task,
                    event,
                    grouped[
                        (arm, task.case_id, canonical_hash(systems[arm]["initial"]))
                    ],
                    systems[arm]["initial"],
                    settings.initial,
                    config,
                )
                output_action = event["protocol_output"]
                if output_action is not None:
                    require(
                        event["attempts"]
                        and json.loads(event["attempts"][-1]["content"])
                        == output_action,
                        "initial action differs from raw response",
                    )
                    decision, _ = finish_initial(
                        INITIAL.validate_python(output_action), task, session
                    )
                    require(
                        decision.model_dump(mode="json") == event["decision"],
                        "initial decision differs",
                    )
                    if decision.status == "completed":
                        require(
                            session.has_observed_source
                            and all(
                                c.valid
                                for c in session.check_span_visibility(
                                    decision.evidence_span_ids
                                )
                            ),
                            "initial bypassed visibility",
                        )
                else:
                    require(
                        event["decision"]["status"] != "completed",
                        "completed initial lacks validated output",
                    )
            else:
                for stage in event["stages"]:
                    role = stage["role"]
                    require(role in systems[arm], "unknown role")
                    validate_stage(
                        task,
                        stage["event"],
                        grouped[
                            (arm, task.case_id, canonical_hash(systems[arm][role]))
                        ],
                        systems[arm][role]
                        + (
                            (
                                "\n"
                                + (
                                    ASSESS_INSTRUCTION
                                    if role == "assessment"
                                    else JUDGE_INSTRUCTION
                                )
                            )
                            if specs[arm][1] == "reviewer"
                            else ""
                        ),
                        getattr(settings, role),
                        config,
                    )
                if is_reliable(arm):
                    validate_reliable(
                        task,
                        event,
                        events["initial"][task.case_id],
                        settings.initial.tools,
                    )
                else:
                    validate_branch(
                        task,
                        event,
                        events["initial"][task.case_id],
                        settings.initial.tools,
                        "v5.1",
                    )
            VerificationDecision.model_validate(event["decision"]).check_input(task)
            done = sum(r["state"] == "done" for r in rows)
            recovery = event["durable_recovery"]
            require(
                done == len(event["attempts"])
                and all(
                    type(recovery[k]) is int and recovery[k] >= 0
                    for k in ("replayed_requests", "new_requests")
                )
                and recovery["replayed_requests"] + recovery["new_requests"] == done,
                "recovery call attribution differs",
            )
            linked_requests += done
        if len(selected) == len(tasks) and arm in arm_map and not arm_map[arm]["abort"]:
            full.append(arm)
        results[arm] = {
            "persisted_cases": len(selected),
            "unrun_case_ids": missing,
            "usage": accounting(arm_requests),
            "metrics": None,
            **({"delivery_metrics": None} if is_reliable(arm) else {}),
        }
    totals = accounting(requests)
    require(totals == record["accounting"], "summary request accounting differs")
    require(
        record["status"] != "finished"
        or (
            full == list(arm_names)
            and not totals["unknown_inflight"]
            and not totals["not_sent"]
        ),
        "finished status lacks complete runs",
    )
    aborts = [a["abort"] for a in arms if a["abort"]]
    if record["status"] == "stopped":
        require(record["reason"] in aborts, "stopped summary lacks persisted stop")
    require(not aborts or record["status"] != "finished", "finished run contains stop")
    # A recoverable interruption is not the end of data collection.
    scoring_arms = (
        full
        if record["status"] in {"finished", "stopped"}
        and not totals["unknown_inflight"]
        else []
    )
    gold = []
    if scoring_arms:
        require(
            digest(dataset / "gold.jsonl") == source["gold_sha256"],
            "gold source hash differs",
        )
        gold = [
            GoldLabel.model_validate(r)
            for r in read_jsonl(dataset / "gold.jsonl")
            if r["case_id"] in task_map
        ]
        require(all(g.split == source["split"] for g in gold), "gold split differs")
    for arm in scoring_arms:
        results[arm]["metrics"] = score_predictions(
            tasks, gold, [events[arm][t.case_id]["decision"] for t in tasks]
        )["metrics"]
        if is_reliable(arm):
            ordered = [events[arm][t.case_id] for t in tasks]
            deliveries = [Delivery.model_validate(e["delivery"]) for e in ordered]
            results[arm]["delivery_metrics"] = {
                "status_counts": {
                    status: sum(d.status == status for d in deliveries)
                    for status in ("completed", "provisional", "needs_review", "failed")
                },
                "consistent_skips": sum(
                    e["controller_route"] == "skipped_no_change" for e in ordered
                ),
                "model_adjudications_completed": sum(
                    e["adjudication_completed"] for e in ordered
                ),
                "provisional_case_ids": [
                    t.case_id
                    for t, d in zip(tasks, deliveries, strict=True)
                    if d.status == "provisional"
                ],
                "selected_quality_including_provisional": score_predictions(
                    tasks,
                    gold,
                    [
                        (d.selected_decision or d.strict_decision).model_dump(
                            mode="json"
                        )
                        for d in deliveries
                    ],
                )["metrics"],
                "note": "Full fixed denominator; provisional quality is separate from strict metrics and paired gains. Consistent skips follow the declared controller policy, not a model adjudication.",
            }
    paired = {}
    policy_comparisons, role_comparisons = {}, {}
    if scoring_arms == list(arm_names):
        for arm in arm_names[1:]:
            paired[arm] = revision_metrics(
                tasks,
                gold,
                [events["initial"][t.case_id]["decision"] for t in tasks],
                [events[arm][t.case_id]["decision"] for t in tasks],
            )
        if comparison:
            for mode in ("self", "reviewer"):
                before, after = "strict_" + mode, "reliable_" + mode
                policy_comparisons[mode] = {
                    "strict_to_reliable": revision_metrics(
                        tasks,
                        gold,
                        [events[before][t.case_id]["decision"] for t in tasks],
                        [events[after][t.case_id]["decision"] for t in tasks],
                    ),
                    "branch_request_delta": results[after]["usage"]["recorded_requests"]
                    - results[before]["usage"]["recorded_requests"],
                    "accuracy_delta": results[after]["metrics"]["accuracy"]
                    - results[before]["metrics"]["accuracy"],
                    "joint_exact_accuracy_delta": results[after]["metrics"][
                        "joint_exact_accuracy"
                    ]
                    - results[before]["metrics"]["joint_exact_accuracy"],
                    "note": "Shared initial only; assessment/judgment replies are fresh, and arm order/service variation remain confounders. Provisional results excluded from strict gains.",
                }
            for kind in ("strict", "reliable"):
                role_comparisons[kind] = revision_metrics(
                    tasks,
                    gold,
                    [events[kind + "_self"][t.case_id]["decision"] for t in tasks],
                    [events[kind + "_reviewer"][t.case_id]["decision"] for t in tasks],
                )
    summary = {
        "schema_version": "durable-audit/v1",
        **({"controller": VERSION} if reliable else {}),
        **(
            {"controller": COMPARISON_VERSION, "order": list(arm_names)}
            if comparison
            else {}
        ),
        "status": record["status"],
        "unique_cases": len(tasks),
        "document_ids": protocol["document_ids"],
        "protocol_sha256": digest(experiment / "protocol.json"),
        "journal_sha256": digest(experiment / "journal.sqlite3"),
        "analysis_source_sha256": digest(Path(__file__)),
        "full_arms": full,
        "scored_arms": scoring_arms,
        "paired_comparison_complete": scoring_arms == list(arm_names),
        "results": results,
        "paired_revision_metrics": paired,
        **(
            {
                "policy_comparisons": policy_comparisons,
                "role_comparisons": role_comparisons,
            }
            if comparison
            else {}
        ),
        "accounting": totals,
        "requests_linked_to_terminal_traces": linked_requests,
        "receipt_only_requests_without_terminal_trace": totals["recorded_requests"]
        - linked_requests,
        "limitations": [
            "Incomplete arms are operational records, not quality comparisons.",
            "Requests without terminal traces have receipt/budget checks only; prompt and tool reconstruction is unavailable.",
            "Replay counts in case metadata are self-reported; actual unique requests and usage are derived from SQLite receipts.",
            "Hashes detect inconsistent artifacts, not a coordinated rewrite of all records or provider authenticity. No network calls during analysis.",
            "New durable runtime; no held-out efficacy or exactly-once provider guarantee.",
        ],
    }
    output.mkdir(parents=True)
    write_json(output / "summary.json", summary)
    for name in ("protocol.json", "experiment.json", "journal.sqlite3"):
        shutil.copy2(experiment / name, output / name)
    for name in (
        "inputs.jsonl",
        "manifest.json",
        *(["gold.jsonl"] if scoring_arms else []),
    ):
        (output / "dataset").mkdir(exist_ok=True)
        shutil.copy2(dataset / name, output / "dataset" / name)
    for path in Path(__file__).parent.glob("*.py"):
        (output / "evaluator").mkdir(exist_ok=True)
        shutil.copy2(path, output / "evaluator" / path.name)
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, required=True)
    parser.add_argument("--experiment", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = analyze_durable(args.dataset, args.experiment, args.output)
    print(
        json.dumps(
            {
                k: result[k]
                for k in (
                    "status",
                    "unique_cases",
                    "full_arms",
                    "paired_comparison_complete",
                    "accounting",
                )
            },
            indent=2,
        )
    )
