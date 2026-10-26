"""Frozen probes with durable, credential-free HTTP phase checkpoints."""

import argparse
import json
import math
import shutil
import sqlite3
from dataclasses import asdict
from pathlib import Path

from app.verification.baseline import digest
from app.verification.durable_runner import atomic_json
from app.verification.provider import ChatProvider, ProviderConfig, ProviderError
from app.verification.request_journal import fingerprint, writer_lock
from scripts import probe_provider_stability as base

VERSION = "provider-phases/v1"
EVENTS = {"request_started", "response_headers", "response_body", "decoded", "failure"}
FIELDS = {
    "event",
    "elapsed_ms",
    "http_status",
    "bytes_read",
    "body_scope",
    "failed_phase",
    "error_code",
}


def prepare(root, public_provider):
    plan = base.prepare(root, public_provider)
    phase_plan = {
        "schema_version": VERSION,
        "base_plan_sha256": digest(root / "plan.json"),
        "source_sha256": digest(Path(__file__)),
        "provider": public_provider,
        "limitations": "Awaiting headers includes local work/DNS/connect/TLS/upload/remote waiting, not isolated model time or TTFT. Body timing is non-streaming full read, not decoding throughput. Observer checkpoint overhead is included. Phase and main receipt commits are separate: interruption between them remains unknown inflight, never resent. Old experiments use archived code, not current-code replay.",
    }
    shutil.copy2(Path(__file__), root / "code/scripts/probe_provider_phases.py")
    atomic_json(root / "phase-plan.json", phase_plan)
    atomic_json(
        root / "phase-prepared.json",
        {"phase_plan_sha256": digest(root / "phase-plan.json"), "api_calls": 0},
    )
    return plan, phase_plan


def validate(root, public_provider):
    plan = base.validate_plan(root, public_provider)
    phase = base.read(root / "phase-plan.json")
    base.require(
        phase["schema_version"] == VERSION
        and phase["provider"] == public_provider
        and phase["base_plan_sha256"] == digest(root / "plan.json")
        and phase["source_sha256"]
        == digest(Path(__file__))
        == digest(root / "code/scripts/probe_provider_phases.py")
        and digest(root / "phase-plan.json")
        == base.read(root / "phase-prepared.json")["phase_plan_sha256"],
        "frozen diagnostic source/plan changed",
    )
    return plan, phase


class DiagnosticProvider:
    def __init__(self, root, config, *, factory=None):
        self.root, self.config = root, config
        self.provider = base.SafeProvider(
            (factory or ChatProvider)(config, observer=self.observe), [config.api_key]
        )
        self.active, self.events = None, []

    def persist(self, *, state="observing", outcome=None):
        with sqlite3.connect(self.root / "journal.sqlite3") as db:
            db.execute(
                """INSERT OR REPLACE INTO transport
                (case_id,request_hash,timeout,state,events,events_hash,outcome_hash)
                VALUES (?,?,?,?,?,?,?)""",
                (
                    self.active["case_id"],
                    self.active["request_hash"],
                    self.active["timeout"],
                    state,
                    json.dumps(self.events, allow_nan=False),
                    fingerprint(self.events),
                    fingerprint(outcome) if outcome is not None else None,
                ),
            )

    def observe(self, event):
        base.require(
            set(event) <= FIELDS and event["event"] in EVENTS, "unexpected trace fields"
        )
        base.require(
            type(event["elapsed_ms"]) in (int, float)
            and math.isfinite(event["elapsed_ms"])
            and event["elapsed_ms"] >= 0,
            "invalid phase time",
        )
        self.events.append(event)
        self.persist()

    def complete(self, messages, *, timeout, max_output_tokens):
        validate(self.root, self.config.public())
        with sqlite3.connect(self.root / "journal.sqlite3") as db:
            db.row_factory = sqlite3.Row
            rows = list(db.execute("SELECT * FROM requests WHERE state='sent'"))
            base.require(
                len(rows) == 1, "diagnostic requires exactly one current intent"
            )
            self.active = dict(rows[0])
            base.require(
                self.active["request_hash"]
                == fingerprint(
                    {"messages": messages, "max_output_tokens": max_output_tokens}
                )
                and self.active["timeout"] == timeout,
                "trace request differs",
            )
            db.execute("""CREATE TABLE IF NOT EXISTS transport (
                case_id TEXT PRIMARY KEY, request_hash TEXT NOT NULL, timeout REAL NOT NULL,
                state TEXT NOT NULL, events TEXT NOT NULL, events_hash TEXT NOT NULL, outcome_hash TEXT
            )""")
            base.require(
                db.execute(
                    "SELECT COUNT(*) FROM transport WHERE case_id=?",
                    (self.active["case_id"],),
                ).fetchone()[0]
                == 0,
                "diagnostic request already attempted",
            )
        self.events = []
        self.persist()
        try:
            reply = self.provider.complete(
                messages, timeout=timeout, max_output_tokens=max_output_tokens
            )
        except ProviderError as exc:
            self.persist(state="finished", outcome={"kind": "error", "code": exc.code})
            raise
        self.persist(
            state="finished",
            outcome={"kind": "completion", "completion": asdict(reply)},
        )
        return reply


def validate_events(events):
    base.require(
        bool(events) and events[0]["event"] == "request_started",
        "missing transport start",
    )
    previous, seen = -1, []
    for event in events:
        base.require(
            set(event) <= FIELDS and event["event"] in EVENTS, "unknown event fields"
        )
        elapsed = event["elapsed_ms"]
        base.require(
            type(elapsed) in (int, float)
            and math.isfinite(elapsed)
            and elapsed >= previous,
            "phase chronology differs",
        )
        previous = elapsed
        name = event["event"]
        base.require(name not in seen, "duplicate phase")
        if name == "response_headers":
            base.require(
                seen == ["request_started"]
                and type(event["http_status"]) is int
                and 100 <= event["http_status"] <= 599,
                "headers phase differs",
            )
        if name == "response_body":
            base.require(
                seen == ["request_started", "response_headers"]
                and type(event["bytes_read"]) is int
                and 0 <= event["bytes_read"] <= 2 * 1024 * 1024 + 1
                and event["body_scope"] in {"complete", "error_excerpt"},
                "body phase differs",
            )
        if name == "decoded":
            base.require(
                seen == ["request_started", "response_headers", "response_body"]
                and events[-2]["body_scope"] == "complete",
                "decode phase differs",
            )
        if name == "failure":
            base.require(
                event == events[-1]
                and event["failed_phase"]
                in {
                    "awaiting_headers",
                    "reading_body",
                    "reading_error_body",
                    "http_error_status",
                    "decoding",
                },
                "failure phase differs",
            )
            status = next(
                (e["http_status"] for e in events if e["event"] == "response_headers"),
                None,
            )
            expected = (
                "awaiting_headers"
                if status is None
                else "decoding"
                if "response_body" in seen
                and events[-2].get("body_scope") == "complete"
                and event["error_code"] == "INVALID_PROVIDER_RESPONSE"
                else "reading_error_body"
                if status == 400
                else "http_error_status"
                if status >= 300
                else "reading_body"
            )
            base.require(
                event["failed_phase"] == expected, "failure attribution differs"
            )
        seen.append(name)
    return {e["event"]: e for e in events}


def audit(root, output):
    base.require(not output.exists(), "choose fresh phase audit directory")
    _, phase_plan = validate(root, base.read(root / "plan.json")["provider"])
    summary = base.audit(root, output / "base")
    with writer_lock(root / "writer.lock"):
        db = sqlite3.connect(
            (root / "journal.sqlite3").resolve().as_uri() + "?mode=ro", uri=True
        )
        db.row_factory = sqlite3.Row
        try:
            requests = [
                dict(r) for r in db.execute("SELECT * FROM requests ORDER BY rowid")
            ]
            exists = db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='transport'"
            ).fetchone()
            traces = (
                {r["case_id"]: dict(r) for r in db.execute("SELECT * FROM transport")}
                if exists
                else {}
            )
        finally:
            db.close()
        base.require(
            set(traces) <= {r["case_id"] for r in requests}, "orphan transport trace"
        )
        phase_rows = []
        for request in requests:
            trace = traces.get(request["case_id"])
            if trace is None:
                base.require(
                    request["state"] != "done", "recorded response lacks trace"
                )
                continue
            base.require(
                trace["request_hash"] == request["request_hash"]
                and trace["timeout"] == request["timeout"]
                and trace["state"] in {"observing", "finished"},
                "trace identity differs",
            )
            events = json.loads(trace["events"])
            base.require(
                fingerprint(events) == trace["events_hash"], "trace hash differs"
            )
            marks = validate_events(events) if events else {}
            if request["state"] == "done":
                payload = json.loads(request["receipt"])
                expected = (
                    {"kind": "completion", "completion": payload["completion"]}
                    if payload["kind"] == "completion"
                    else {"kind": "error", "code": payload["code"]}
                )
                base.require(
                    trace["state"] == "finished"
                    and trace["outcome_hash"] == fingerprint(expected)
                    and bool(marks),
                    "trace response link differs",
                )
                base.require(
                    events[-1]["elapsed_ms"] <= payload["duration_ms"] + 1,
                    "phase exceeds response duration",
                )
                if payload["kind"] == "completion":
                    base.require(
                        "decoded" in marks and "failure" not in marks,
                        "completion phases differ",
                    )
                elif payload["code"] != "CREDENTIAL_ECHO":
                    base.require(
                        "failure" in marks
                        and marks["failure"]["error_code"] == payload["code"],
                        "error phases differ",
                    )
            phase_rows.append(
                {
                    "probe_id": request["case_id"],
                    "request_state": request["state"],
                    "trace_state": trace["state"],
                    "headers_elapsed_ms": marks.get("response_headers", {}).get(
                        "elapsed_ms"
                    ),
                    "body_read_ms": marks["response_body"]["elapsed_ms"]
                    - marks["response_headers"]["elapsed_ms"]
                    if "response_body" in marks
                    else None,
                    "body_scope": marks.get("response_body", {}).get("body_scope"),
                    "bytes_read": marks.get("response_body", {}).get("bytes_read"),
                    "failed_phase": marks.get("failure", {}).get("failed_phase"),
                    "events": events,
                }
            )
        base.require(
            digest(root / "journal.sqlite3") == summary["journal_sha256"],
            "journal changed between audits",
        )
        result = {
            "schema_version": "provider-phase-audit/v1",
            "phase_plan_sha256": digest(root / "phase-plan.json"),
            "journal_sha256": summary["journal_sha256"],
            "status": summary["status"],
            "reason": summary["reason"],
            "base": summary,
            "phase_rows": phase_rows,
            "limitations": phase_plan["limitations"],
        }
        atomic_json(output / "summary.json", result)
        for name in ("phase-plan.json", "phase-prepared.json"):
            shutil.copy2(root / name, output / name)
        shutil.copy2(Path(__file__), output / "phase_auditor.py")
        return result


def execute(root, instance, public_provider, *, resume=False):
    validate(root, public_provider)
    return base.execute(root, instance, public_provider, resume=resume)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--prepare", action="store_true")
    parser.add_argument("--audit-only", action="store_true")
    parser.add_argument("--analysis", type=Path)
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--env-file", type=Path, default=Path(".env"))
    parser.add_argument("--site", type=int, default=1)
    parser.add_argument("--model", default="ministral-14b-latest")
    args = parser.parse_args()
    if args.audit_only:
        result = audit(args.output, args.analysis or args.output / "analysis")
    else:
        config = ProviderConfig.from_env(
            args.env_file, site=args.site, model=args.model
        )
        if args.prepare:
            _, plan = prepare(args.output, config.public())
            print(
                json.dumps(
                    {
                        "prepared": True,
                        "planned_requests": 16,
                        "api_calls": 0,
                        "phase_plan_sha256": digest(args.output / "phase-plan.json"),
                        "base_plan_sha256": plan["base_plan_sha256"],
                    }
                )
            )
            return 0
        execute(
            args.output,
            DiagnosticProvider(args.output, config),
            config.public(),
            resume=args.resume,
        )
        result = audit(args.output, args.analysis or args.output / "analysis")
    print(
        json.dumps(
            {
                "status": result["status"],
                "accounting": result["base"]["accounting"],
                "phase_records": len(result["phase_rows"]),
            }
        )
    )
    return 0 if args.audit_only or result["status"] == "finished" else 2


if __name__ == "__main__":
    raise SystemExit(main())
