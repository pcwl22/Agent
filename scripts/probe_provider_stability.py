"""Frozen synthetic context/output/timeout probes; durable receipts, no agent gold."""

import argparse
import json
import secrets
import shutil
import sqlite3
import sys
import time
from collections import Counter
from dataclasses import asdict, replace
from datetime import datetime, timezone
from pathlib import Path

from app.verification.baseline import RunConfig, digest, unique_json
from app.verification.controller_comparison import SERVICE_POLICY, ServiceBudget
from app.verification.durable_runner import atomic_json
from app.verification.provider import ChatProvider, ProviderConfig, ProviderError
from app.verification.request_journal import (
    JournalBlocked,
    JournalProvider,
    RequestJournal,
    fingerprint,
    writer_lock,
)
from scripts.verify_provider_models import exact_json

VERSION = "provider-stability/v1"
ARM = "stability"
EXTRA_STOPS = {"CREDENTIAL_ECHO", "CONTEXT_REJECTED", "RESPONSE_TOO_LARGE"}


def sources():
    paths = list(Path("app/verification").glob("*.py")) + [
        Path(__file__),
        Path("scripts/verify_provider_models.py"),
    ]
    return {
        p.relative_to(Path.cwd()).as_posix()
        if p.is_absolute()
        else p.as_posix(): digest(p)
        for p in sorted(paths)
    }


def make_tasks():
    tasks = {}
    for repeat in (1, 2):
        positions = [i * 649 // 47 for i in range(48)]
        facts = {
            f"P{i:03d}": {"code": secrets.token_hex(6), "record_id": position}
            for i, position in enumerate(positions)
        }
        targets = {
            item[
                "record_id"
            ]: f"Record {item['record_id']:04d}: Project {name} has verification code {item['code']}."
            for name, item in facts.items()
        }
        long_lines = [
            targets.get(
                i,
                f"Record {i:04d}: Entity D{i:04d} must archive invoice batch {i + 1000} for routine internal accounting only.",
            )
            for i in range(650)
        ]
        for context, document in (
            ("short", "\n".join(targets.values())),
            ("long", "\n".join(long_lines)),
        ):
            for output, names in (
                ("small", ["P000", "P023", "P047"]),
                ("large", list(facts)),
            ):
                expected = {name: facts[name] for name in names}
                messages = [
                    {
                        "role": "system",
                        "content": "Extract verification codes from the synthetic source records. Return only one JSON object with exactly the requested project keys. Each value contains exactly code (string) and record_id (integer). No explanation or other keys.",
                    },
                    {
                        "role": "user",
                        "content": document
                        + "\n\nRequested projects: "
                        + ", ".join(names),
                    },
                ]
                tasks[f"r{repeat}-{context}-{output}"] = {
                    "repeat": repeat,
                    "context": context,
                    "output": output,
                    "document_characters": len(document),
                    "requested_records": len(names),
                    "messages": messages,
                    "messages_sha256": fingerprint(messages),
                    "expected": expected,
                }
    return tasks


def schedule(tasks):
    # Each of the eight cells occurs once per round. Pair order reverses in round two.
    first = [
        ("short", "small", 60),
        ("long", "large", 120),
        ("short", "large", 120),
        ("long", "small", 60),
        ("long", "small", 120),
        ("short", "large", 60),
        ("long", "large", 60),
        ("short", "small", 120),
    ]
    rows = []
    for repeat, order in ((1, first), (2, list(reversed(first)))):
        for context, output, timeout in order:
            key = f"r{repeat}-{context}-{output}"
            rows.append(
                {
                    "probe_id": f"probe-{len(rows) + 1:02d}",
                    "task_id": key,
                    "timeout": timeout,
                }
            )
    assert {r["task_id"] for r in rows} == set(tasks)
    return rows


def read(path):
    return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique_json)


def require(condition, message):
    if not condition:
        raise ValueError(message)


def prepare(root, public_provider):
    require(not root.exists(), "choose a fresh probe directory")
    tasks = make_tasks()
    config = RunConfig(
        concurrency=1,
        max_attempts=1,
        max_rate_limit_events=1,
        min_request_interval=10,
        request_timeout=120,
        max_output_tokens=4096,
        max_calls=16,
        max_seconds=2400,
    )
    config.validate()
    plan = {
        "schema_version": VERSION,
        "prepared_at_utc": datetime.now(timezone.utc).isoformat(),
        "provider": public_provider,
        "tasks": tasks,
        "order": schedule(tasks),
        "config": asdict(config),
        "sources": sources(),
        "runtime_python": sys.version,
        "service_policy": SERVICE_POLICY,
        "extra_stops": sorted(EXTRA_STOPS),
        "policy": "Synthetic tasks only; same source/expected extraction for paired timeout settings; no retries, no site rotation. First 429/fatal HTTP, 3 service errors in last 5 recorded responses, or credential echo/context rejection/oversize stops. Reuse committed replies; block unknown inflight; downtime consumes original dispatch budget.",
        "limitations": "Two sequential observations per cell on one proxy/model alias, fixed balanced order, no independence/production availability claim. Total provider elapsed time does not separate networking/queueing/prefill/reasoning/decoding. urllib timeout applies to blocking operations, not a guaranteed total wall deadline. Dispatch budget does not interrupt a running transport. Synthetic extraction differs from agent reasoning; longer timeout is not yet validated for the contract pipeline. No trusted price schedule or model-identity attestation.",
        "timeout_reference": "https://docs.python.org/3.12/library/urllib.request.html#urllib.request.urlopen",
    }
    root.mkdir(parents=True)
    for name in plan["sources"]:
        target = root / "code" / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(name, target)
    atomic_json(root / "plan.json", plan)
    atomic_json(
        root / "prepared.json",
        {"plan_sha256": digest(root / "plan.json"), "api_calls": 0},
    )
    return plan


def validate_plan(root, public_provider):
    plan = read(root / "plan.json")
    require(
        digest(root / "plan.json") == read(root / "prepared.json")["plan_sha256"],
        "prepared plan changed",
    )
    require(
        plan["schema_version"] == VERSION and plan["provider"] == public_provider,
        "probe/provider differs",
    )
    require(sources() == plan["sources"], "use frozen probe source version")
    for name, sha in plan["sources"].items():
        require(digest(root / "code" / name) == sha, "frozen source snapshot differs")
    require(
        plan["service_policy"] == SERVICE_POLICY
        and plan["extra_stops"] == sorted(EXTRA_STOPS),
        "stop policy differs",
    )
    require(plan["order"] == schedule(plan["tasks"]), "schedule differs")
    for task in plan["tasks"].values():
        require(
            fingerprint(task["messages"]) == task["messages_sha256"],
            "probe messages changed",
        )
    return plan


class ProbeBudget(ServiceBudget):
    def receipt_abort(self, receipt):
        if receipt.get("kind") == "error" and receipt["code"] in EXTRA_STOPS:
            return receipt["code"]
        return super().receipt_abort(receipt)


class SafeProvider:
    def __init__(self, provider, private_values=()):
        self.provider, self.private_values = (
            provider,
            tuple(v for v in private_values if v),
        )

    def complete(self, messages, **kwargs):
        reply = self.provider.complete(messages, **kwargs)
        serialized = json.dumps(asdict(reply), ensure_ascii=False)
        if any(v in serialized for v in self.private_values):
            raise ProviderError("CREDENTIAL_ECHO")
        usage = reply.usage
        return replace(
            reply,
            usage={
                k: usage[k]
                for k in ("prompt_tokens", "completion_tokens", "total_tokens")
                if type(usage.get(k)) is int and usage[k] >= 0
            }
            if isinstance(usage, dict)
            else None,
        )


def stage_identity(row, task):
    return {
        "probe_id": row["probe_id"],
        "messages_sha256": task["messages_sha256"],
        "timeout": row["timeout"],
    }


def outcome(reply, task):
    valid, exact = exact_json(reply.content, task["expected"])
    return {
        "json_object_valid": valid,
        "exact_match": exact,
        "passed": exact and reply.finish_reason == "stop",
        "finish_reason": reply.finish_reason,
    }


def execute(root, provider, public_provider, *, resume=False):
    plan = validate_plan(root, public_provider)
    require(
        resume == (root / "journal.sqlite3").exists(),
        "new collection needs no journal; recovery needs --resume",
    )
    with writer_lock(root / "writer.lock"):
        if (root / "collection.json").exists():
            require(
                read(root / "collection.json")["status"] in {"interrupted", "blocked"},
                "terminal collection cannot be rerun",
            )
        journal = RequestJournal(root / "journal.sqlite3", plan)
        budget = ProbeBudget(RunConfig(**plan["config"]), journal, ARM)
        state, reason = "running", None
        try:
            journal.check_inflight()
            if budget.abort_code:
                state, reason = "stopped", budget.abort_code
            else:
                for row in plan["order"]:
                    probe_id, task = row["probe_id"], plan["tasks"][row["task_id"]]
                    if journal.event(ARM, probe_id) is not None:
                        continue
                    if (
                        sources() != plan["sources"]
                        or digest(root / "plan.json")
                        != read(root / "prepared.json")["plan_sha256"]
                    ):
                        raise JournalBlocked("FROZEN_SOURCE_OR_PLAN_CHANGED")
                    budget.case(probe_id)
                    budget.start_stage(stage_identity(row, task))
                    previous = budget.request()
                    if (
                        not (previous and previous["state"] == "done")
                        and budget.config.max_seconds
                        - (time.monotonic() - budget.started)
                        < row["timeout"]
                    ):
                        budget.abort("RUN_DEADLINE")
                        state, reason = "stopped", budget.abort_code
                        break
                    estimate = (
                        len(json.dumps(task["messages"], ensure_ascii=False).encode())
                        + 512
                    )
                    if (
                        estimate + budget.config.max_output_tokens
                        > budget.config.context_token_limit
                    ):
                        budget.abort("CONTEXT_PREFLIGHT_EXCEEDED")
                        state, reason = "stopped", budget.abort_code
                        break
                    allowed, code = budget.reserve(
                        estimate + budget.config.max_output_tokens
                    )
                    if not allowed:
                        budget.abort(code)
                        state, reason = "stopped", budget.abort_code
                        break
                    # Reservation may wait for spacing; preserve the full configured timeout.
                    if (
                        not (previous and previous["state"] == "done")
                        and budget.config.max_seconds
                        - (time.monotonic() - budget.started)
                        < row["timeout"]
                    ):
                        budget.abort("RUN_DEADLINE")
                        state, reason = "stopped", budget.abort_code
                        break
                    print(
                        json.dumps(
                            {
                                "probe_id": probe_id,
                                "context": task["context"],
                                "output": task["output"],
                                "timeout": row["timeout"],
                                "phase": "request",
                            }
                        ),
                        flush=True,
                    )
                    event = {
                        "probe_id": probe_id,
                        "task_id": row["task_id"],
                        "timeout": row["timeout"],
                        "error_code": None,
                        "outcome": None,
                    }
                    try:
                        reply = JournalProvider(provider, budget).complete(
                            task["messages"],
                            timeout=row["timeout"],
                            max_output_tokens=budget.config.max_output_tokens,
                        )
                        event["outcome"] = outcome(reply, task)
                    except ProviderError as exc:
                        event["error_code"] = exc.code
                    require(
                        len(budget.consumed) == 1,
                        "probe did not consume exactly one receipt",
                    )
                    event["replayed_requests"] = budget.replayed
                    journal.save_event(ARM, probe_id, event)
                    print(
                        json.dumps(
                            {
                                "probe_id": probe_id,
                                "phase": "recorded",
                                "error_code": event["error_code"],
                                "passed": event["outcome"]["passed"]
                                if event["outcome"]
                                else False,
                            }
                        ),
                        flush=True,
                    )
                    if budget.abort_code:
                        state, reason = "stopped", budget.abort_code
                        break
                if state == "running":
                    state = "finished"
        except JournalBlocked as exc:
            state, reason = "blocked", str(exc)
        except BaseException:
            state, reason = "interrupted", "EXECUTION_INTERRUPTED"
            raise
        finally:
            try:
                events = [journal.event(ARM, r["probe_id"]) for r in plan["order"]]
                record = {
                    "schema_version": "provider-stability-collection/v1",
                    "plan_sha256": digest(root / "plan.json"),
                    "status": state,
                    "reason": reason,
                    "persisted_probes": sum(e is not None for e in events),
                    "unrun_probe_ids": [
                        r["probe_id"]
                        for r, e in zip(plan["order"], events, strict=True)
                        if e is None
                    ],
                    "accounting": journal.accounting(),
                }
                atomic_json(root / "collection.json", record)
            finally:
                journal.close()
        return record


def audit(root, output):
    """Independently reconstruct exact responses, schedule, stops and accounting."""
    require(not output.exists(), "choose a fresh audit directory")
    with writer_lock(root / "writer.lock"):
        plan, record = read(root / "plan.json"), read(root / "collection.json")
        validate_plan(root, plan["provider"])
        require(
            record["status"] in {"finished", "stopped", "blocked", "interrupted"}
            and record["plan_sha256"] == digest(root / "plan.json"),
            "nonterminal/mismatched collection",
        )
        db = sqlite3.connect(
            (root / "journal.sqlite3").resolve().as_uri() + "?mode=ro", uri=True
        )
        db.row_factory = sqlite3.Row
        try:
            db.execute("BEGIN")
            require(
                json.loads(
                    db.execute(
                        "SELECT value FROM meta WHERE key='identity'"
                    ).fetchone()[0]
                )
                == plan,
                "database identity differs",
            )
            arms = list(db.execute("SELECT * FROM arms"))
            require(len(arms) == 1 and arms[0]["name"] == ARM, "unexpected arm")
            requests = [
                dict(r)
                for r in db.execute(
                    "SELECT rowid AS request_id,* FROM requests ORDER BY rowid"
                )
            ]
            stage_rows = list(db.execute("SELECT * FROM stages"))
            stages = {r["case_id"]: dict(r) for r in stage_rows}
            require(len(stages) == len(stage_rows), "duplicate probe stages")
            cases = {}
            for r in db.execute("SELECT * FROM cases"):
                event = json.loads(r["event"], object_pairs_hook=unique_json)
                require(
                    r["arm"] == ARM
                    and fingerprint(event) == r["event_hash"]
                    and r["case_id"] == event["probe_id"],
                    "case identity/hash differs",
                )
                cases[r["case_id"]] = event
        finally:
            db.close()
        planned = {r["probe_id"]: r for r in plan["order"]}
        ids = [r["probe_id"] for r in plan["order"]]
        require(
            [r["case_id"] for r in requests] == ids[: len(requests)],
            "request prefix differs",
        )
        require(set(cases) <= set(ids), "unknown case")
        require(set(stages) <= set(ids), "unknown stage")
        for key, stage in stages.items():
            require(
                stage["arm"] == ARM
                and stage["stage"]
                == fingerprint(
                    stage_identity(planned[key], plan["tasks"][planned[key]["task_id"]])
                )
                and stage["started"] >= arms[0]["started"],
                "stage identity differs",
            )
        require(
            [p for p in ids if p in cases] == ids[: len(cases)], "case prefix differs"
        )
        require(
            record["persisted_probes"] == len(cases)
            and record["unrun_probe_ids"] == [p for p in ids if p not in cases],
            "summary coverage differs",
        )
        require(
            len(requests) <= plan["config"]["max_calls"]
            and sum(r["tokens"] for r in requests)
            <= plan["config"]["max_reserved_tokens"],
            "request budget exceeded",
        )
        require(
            len({r["case_id"] for r in requests}) == len(requests),
            "duplicate probe request",
        )
        require(
            sum(r["state"] != "done" for r in requests) <= 1,
            "multiple unfinished requests",
        )
        rows, service_flags, previous_sent, stopped = [], [], None, None
        for i, r in enumerate(requests):
            require(
                r["case_id"] in planned
                and r["arm"] == ARM
                and r["position"] == 0
                and r["state"] in {"reserved", "sent", "done"},
                "unknown request identity/state",
            )
            spec = planned[r["case_id"]]
            task = plan["tasks"][spec["task_id"]]
            require(
                r["stage"] == fingerprint(stage_identity(spec, task))
                and r["case_id"] in stages,
                "stage identity differs",
            )
            tokens = (
                len(json.dumps(task["messages"], ensure_ascii=False).encode())
                + 512
                + plan["config"]["max_output_tokens"]
            )
            require(
                r["tokens"] == tokens
                and tokens <= plan["config"]["context_token_limit"],
                "token reservation differs",
            )
            if r["state"] == "reserved":
                require(
                    all(
                        r[k] is None
                        for k in (
                            "request_hash",
                            "sent_at",
                            "timeout",
                            "receipt",
                            "receipt_hash",
                        )
                    )
                    and r["case_id"] not in cases,
                    "reserved request has response",
                )
                require(i == len(requests) - 1, "unsent request is not last")
                continue
            require(
                r["request_hash"]
                == fingerprint(
                    {
                        "messages": task["messages"],
                        "max_output_tokens": plan["config"]["max_output_tokens"],
                    }
                )
                and r["timeout"] == spec["timeout"],
                "request hash/timeout differs",
            )
            require(
                r["sent_at"] >= stages[r["case_id"]]["started"] >= arms[0]["started"]
                and r["sent_at"] + spec["timeout"]
                <= arms[0]["started"] + plan["config"]["max_seconds"] + 0.1,
                "dispatch deadline differs",
            )
            require(
                previous_sent is None
                or r["sent_at"] - previous_sent
                >= plan["config"]["min_request_interval"] - 0.05,
                "request spacing differs",
            )
            previous_sent = r["sent_at"]
            if r["state"] == "sent":
                require(
                    r["receipt"] is None
                    and r["receipt_hash"] is None
                    and r["case_id"] not in cases
                    and i == len(requests) - 1,
                    "invalid unknown inflight",
                )
                continue
            payload = json.loads(r["receipt"], object_pairs_hook=unique_json)
            require(
                fingerprint(payload) == r["receipt_hash"]
                and payload["kind"] in {"completion", "error"},
                "receipt hash/type differs",
            )
            require(
                type(payload["duration_ms"]) in (int, float)
                and 0 <= payload["duration_ms"] < float("inf"),
                "invalid duration",
            )
            expected_outcome, error = None, None
            if payload["kind"] == "completion":
                reply = payload["completion"]
                try:
                    value = json.loads(
                        reply["content"],
                        object_pairs_hook=unique_json,
                        parse_constant=lambda _: (_ for _ in ()).throw(
                            ValueError("nonfinite JSON")
                        ),
                    )
                    valid = isinstance(value, dict)
                    exact = valid and json.dumps(value, sort_keys=True) == json.dumps(
                        task["expected"], sort_keys=True
                    )
                except (ValueError, TypeError):
                    valid, exact = False, False
                expected_outcome = {
                    "json_object_valid": valid,
                    "exact_match": exact,
                    "passed": exact and reply["finish_reason"] == "stop",
                    "finish_reason": reply["finish_reason"],
                }
            else:
                error = payload["code"]
            event = cases.get(r["case_id"])
            if event:
                require(
                    event["task_id"] == spec["task_id"]
                    and event["timeout"] == spec["timeout"]
                    and event["outcome"] == expected_outcome
                    and event["error_code"] == error
                    and type(event["replayed_requests"]) is int
                    and event["replayed_requests"] in (0, 1),
                    "case differs from raw response",
                )
            service_flags.append(
                payload["kind"] == "error"
                and (
                    error
                    in {"TIMEOUT", "CONNECTION_ERROR", "INVALID_PROVIDER_RESPONSE"}
                    or (
                        error
                        and len(error) == 8
                        and error.startswith("HTTP_5")
                        and error[5:].isdigit()
                    )
                )
            )
            abort = (
                "RATE_LIMIT_CIRCUIT_OPEN"
                if error == "HTTP_429"
                else error
                if error
                in {
                    "HTTP_400",
                    "HTTP_401",
                    "HTTP_402",
                    "HTTP_403",
                    "HTTP_404",
                    "HTTP_422",
                    "CREDENTIAL_ECHO",
                    "CONTEXT_REJECTED",
                    "RESPONSE_TOO_LARGE",
                }
                else "SERVICE_ERROR_CIRCUIT_OPEN"
                if sum(service_flags[-5:]) >= 3
                else None
            )
            if abort:
                require(
                    i == len(requests) - 1 and arms[0]["abort"] == abort,
                    "stop not persisted or later requests sent",
                )
                stopped = abort
            rows.append(
                {
                    "probe_id": r["case_id"],
                    "task_id": spec["task_id"],
                    "repeat": task["repeat"],
                    "context": task["context"],
                    "output": task["output"],
                    "timeout": spec["timeout"],
                    "source_characters": task["document_characters"],
                    "requested_records": task["requested_records"],
                    "latency_seconds": payload["duration_ms"] / 1000,
                    "outcome": expected_outcome,
                    "error_code": error,
                    "terminal_case_saved": bool(event),
                    "usage": payload.get("completion", {}).get("usage"),
                }
            )
        require(
            all(p in {r["probe_id"] for r in rows} for p in cases),
            "case lacks recorded response",
        )
        require(
            not arms[0]["abort"]
            or arms[0]["abort"] == stopped
            or arms[0]["abort"]
            in {"RUN_DEADLINE", "RUN_BUDGET_EXCEEDED", "CONTEXT_PREFLIGHT_EXCEEDED"},
            "unjustified abort",
        )
        if record["status"] == "finished":
            require(
                len(cases) == len(ids)
                and not arms[0]["abort"]
                and all(r["state"] == "done" for r in requests),
                "finished collection incomplete",
            )
        if record["status"] == "stopped":
            require(
                record["reason"] == arms[0]["abort"] and bool(arms[0]["abort"]),
                "stop reason differs",
            )
        # Independent receipt accounting; no dataset or evaluator-owned gold access.
        done = [json.loads(r["receipt"]) for r in requests if r["state"] == "done"]
        known = [
            p["completion"]["usage"]
            for p in done
            if p["kind"] == "completion"
            and isinstance(p["completion"]["usage"], dict)
            and all(
                type(p["completion"]["usage"].get(k)) is int
                and p["completion"]["usage"][k] >= 0
                for k in ("prompt_tokens", "completion_tokens")
            )
        ]
        totals = {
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
        require(totals == record["accounting"], "summary accounting differs")
        cells = {}
        for context in ("short", "long"):
            for output_size in ("small", "large"):
                for timeout in (60, 120):
                    key = f"{context}-{output_size}-{timeout}"
                    selected = [
                        r
                        for r in rows
                        if (r["context"], r["output"], r["timeout"])
                        == (context, output_size, timeout)
                    ]
                    successes = [
                        r for r in selected if r["outcome"] and r["outcome"]["passed"]
                    ]
                    complete = len(selected) == 2 and all(
                        r["terminal_case_saved"] for r in selected
                    )
                    cells[key] = {
                        "planned": 2,
                        "recorded": len(selected),
                        "complete_cell": complete,
                        "passed": len(successes),
                        "pass_rate": len(successes) / 2 if complete else None,
                        "provider_errors": dict(
                            Counter(
                                r["error_code"] for r in selected if r["error_code"]
                            )
                        ),
                        "recorded_latencies_seconds": [
                            r["latency_seconds"] for r in selected
                        ],
                        "successful_latencies_seconds": [
                            r["latency_seconds"] for r in successes
                        ],
                    }
        summary = {
            "schema_version": "provider-stability-audit/v1",
            "status": record["status"],
            "reason": record["reason"],
            "plan_sha256": digest(root / "plan.json"),
            "journal_sha256": digest(root / "journal.sqlite3"),
            "audit_source_sha256": digest(Path(__file__)),
            "provider": plan["provider"],
            "accounting": totals,
            "planned_probes": len(ids),
            "persisted_probes": len(cases),
            "unknown_inflight": totals["unknown_inflight"],
            "requests_linked_to_terminal_cases": sum(
                r["terminal_case_saved"] for r in rows
            ),
            "receipt_only_requests": sum(not r["terminal_case_saved"] for r in rows),
            "unrun_probe_ids": record["unrun_probe_ids"],
            "cells": cells,
            "rows": rows,
            "cost_amount": None,
            "limitations": plan["limitations"],
        }
        output.mkdir(parents=True)
        for name in (
            "plan.json",
            "prepared.json",
            "collection.json",
            "journal.sqlite3",
        ):
            shutil.copy2(root / name, output / name)
        shutil.copy2(Path(__file__), output / "auditor.py")
        atomic_json(output / "summary.json", summary)
        return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--prepare", action="store_true")
    parser.add_argument("--audit-only", action="store_true")
    parser.add_argument("--analysis", type=Path)
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--env-file", type=Path, default=Path(".env"))
    parser.add_argument("--site", type=int, default=1)
    parser.add_argument("--model", default="qwen3.8-27b-262k")
    args = parser.parse_args()
    if args.audit_only:
        result = audit(args.output, args.analysis or args.output / "analysis")
        print(
            json.dumps(
                {"status": result["status"], "accounting": result["accounting"]},
                indent=2,
            )
        )
        return 0
    provider = ProviderConfig.from_env(args.env_file, site=args.site, model=args.model)
    if args.prepare:
        plan = prepare(args.output, provider.public())
        print(
            json.dumps(
                {
                    "prepared": True,
                    "planned_requests": len(plan["order"]),
                    "plan_sha256": digest(args.output / "plan.json"),
                    "api_calls": 0,
                },
                indent=2,
            )
        )
        return 0
    record = execute(
        args.output,
        SafeProvider(ChatProvider(provider), [provider.api_key]),
        provider.public(),
        resume=args.resume,
    )
    result = audit(args.output, args.analysis or args.output / "analysis")
    print(
        json.dumps(
            {"status": record["status"], "accounting": result["accounting"]}, indent=2
        )
    )
    return 0 if record["status"] == "finished" else 2


if __name__ == "__main__":
    raise SystemExit(main())
