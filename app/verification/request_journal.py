"""Single-writer request receipts. A sent request without a receipt is never resent."""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import time
from contextlib import contextmanager
from dataclasses import asdict
from pathlib import Path

from app.verification.baseline import Budget
from app.verification.provider import Completion, ProviderError


def packed(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False)


def fingerprint(value):
    return hashlib.sha256(packed(value).encode()).hexdigest()


class JournalBlocked(RuntimeError):
    """Recovery requires reconciliation, not another provider request."""


@contextmanager
def writer_lock(path):
    stream = path.open("a+b")
    locked = False
    try:
        if not path.stat().st_size:
            stream.write(b"0")
            stream.flush()
        stream.seek(0)
        if os.name == "nt":
            import msvcrt

            msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        locked = True
        yield
    finally:
        if locked:
            stream.seek(0)
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(stream.fileno(), fcntl.LOCK_UN)
        stream.close()


class RequestJournal:
    def __init__(self, path: Path, identity: dict):
        self.db = sqlite3.connect(path, timeout=5)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA synchronous=FULL")
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS arms (
                name TEXT PRIMARY KEY, started REAL NOT NULL, abort TEXT NOT NULL DEFAULT ''
            );
            CREATE TABLE IF NOT EXISTS stages (
                arm TEXT, case_id TEXT, stage TEXT, started REAL NOT NULL,
                PRIMARY KEY (arm, case_id, stage)
            );
            CREATE TABLE IF NOT EXISTS requests (
                arm TEXT, case_id TEXT, stage TEXT, position INTEGER,
                tokens INTEGER NOT NULL, state TEXT NOT NULL,
                request_hash TEXT, sent_at REAL, timeout REAL,
                receipt TEXT, receipt_hash TEXT,
                PRIMARY KEY (arm, case_id, stage, position)
            );
            CREATE TABLE IF NOT EXISTS cases (
                arm TEXT, case_id TEXT, event TEXT NOT NULL, event_hash TEXT NOT NULL,
                PRIMARY KEY (arm, case_id)
            );
        """)
        try:
            row = self.db.execute(
                "SELECT value FROM meta WHERE key='identity'"
            ).fetchone()
            if row is None:
                with self.db:
                    self.db.execute(
                        "INSERT INTO meta VALUES ('identity', ?)", (packed(identity),)
                    )
            elif row[0] != packed(identity):
                raise JournalBlocked("JOURNAL_IDENTITY_CHANGED")
            self.tick()
        except BaseException:
            self.db.close()
            raise

    def close(self):
        self.db.close()

    def tick(self):
        now = time.time()
        prior = self.db.execute("SELECT value FROM meta WHERE key='clock'").fetchone()
        if prior and now < float(prior[0]):
            raise JournalBlocked("WALL_CLOCK_MOVED_BACKWARD")
        with self.db:
            self.db.execute(
                "INSERT OR REPLACE INTO meta VALUES ('clock', ?)", (str(now),)
            )
        return now

    def check_inflight(self):
        for row in self.db.execute("SELECT state, receipt, receipt_hash FROM requests"):
            if row["state"] not in {"reserved", "sent", "done"}:
                raise JournalBlocked("INVALID_REQUEST_STATE")
            if row["state"] == "done":
                if (
                    row["receipt"] is None
                    or fingerprint(json.loads(row["receipt"])) != row["receipt_hash"]
                ):
                    raise JournalBlocked("REQUEST_RECEIPT_CHANGED")
            elif row["receipt"] is not None:
                raise JournalBlocked("INVALID_REQUEST_STATE")
        for row in self.db.execute("SELECT arm, case_id FROM cases"):
            self.event(row["arm"], row["case_id"])
        if self.db.execute(
            "SELECT 1 FROM requests WHERE state='sent' LIMIT 1"
        ).fetchone():
            raise JournalBlocked("UNKNOWN_INFLIGHT_REQUEST")

    def event(self, arm, case_id):
        row = self.db.execute(
            "SELECT * FROM cases WHERE arm=? AND case_id=?", (arm, case_id)
        ).fetchone()
        if row is None:
            return None
        event = json.loads(row["event"])
        if fingerprint(event) != row["event_hash"]:
            raise JournalBlocked("CASE_RECEIPT_CHANGED")
        return event

    def save_event(self, arm, case_id, event):
        with self.db:
            self.db.execute(
                "INSERT INTO cases VALUES (?, ?, ?, ?)",
                (
                    arm,
                    case_id,
                    json.dumps(event, ensure_ascii=False, allow_nan=False),
                    fingerprint(event),
                ),
            )

    def accounting(self):
        rows = list(self.db.execute("SELECT state, receipt FROM requests"))
        receipts = [json.loads(r["receipt"]) for r in rows if r["receipt"] is not None]
        usages = [
            r["completion"]["usage"]
            for r in receipts
            if r["kind"] == "completion"
            and isinstance(r["completion"]["usage"], dict)
            and all(
                type(r["completion"]["usage"].get(k)) is int
                and r["completion"]["usage"][k] >= 0
                for k in ("prompt_tokens", "completion_tokens")
            )
        ]
        return {
            "reservations": len(rows),
            "not_sent": sum(r["state"] == "reserved" for r in rows),
            "unknown_inflight": sum(r["state"] == "sent" for r in rows),
            "recorded_requests": len(receipts),
            "known_usage_requests": len(usages),
            "unknown_usage_requests": len(receipts) - len(usages),
            "known_prompt_tokens": sum(u.get("prompt_tokens", 0) for u in usages)
            if usages
            else None,
            "known_completion_tokens": sum(
                u.get("completion_tokens", 0) for u in usages
            )
            if usages
            else None,
            "unknown_inflight_usage": None,
        }


class JournalBudget(Budget):
    """Restore run/stage wall deadlines and reserve real requests exactly once."""

    def __init__(self, config, journal, arm):
        super().__init__(config)
        self.journal, self.arm = journal, arm
        now = journal.tick()
        with journal.db:
            journal.db.execute(
                "INSERT OR IGNORE INTO arms(name, started) VALUES (?, ?)", (arm, now)
            )
        row = journal.db.execute("SELECT * FROM arms WHERE name=?", (arm,)).fetchone()
        self.started = time.monotonic() - (now - row["started"])
        self.abort_code = row["abort"]
        totals = journal.db.execute(
            "SELECT COUNT(*), COALESCE(SUM(tokens), 0) FROM requests WHERE arm=?",
            (arm,),
        ).fetchone()
        self.calls, self.reserved = totals[0], totals[1]
        last_sent = journal.db.execute("SELECT MAX(sent_at) FROM requests").fetchone()[
            0
        ]
        self.next_request_at = time.monotonic() + max(
            0, (last_sent or 0) + config.min_request_interval - now
        )
        self.replayed = 0

    def case(self, case_id):
        self.case_id = case_id
        self.replayed = 0
        self.consumed = set()

    def start_stage(self, stage):
        now = self.journal.tick()
        self.stage, self.position = fingerprint(stage), 0
        with self.journal.db:
            self.journal.db.execute(
                "INSERT OR IGNORE INTO stages VALUES (?, ?, ?, ?)",
                (self.arm, self.case_id, self.stage, now),
            )
        row = self.journal.db.execute(
            "SELECT started FROM stages WHERE arm=? AND case_id=? AND stage=?",
            (self.arm, self.case_id, self.stage),
        ).fetchone()
        return time.monotonic() - (now - row[0])

    @property
    def key(self):
        return self.arm, self.case_id, self.stage, self.position

    def request(self):
        return self.journal.db.execute(
            "SELECT * FROM requests WHERE arm=? AND case_id=? AND stage=? AND position=?",
            self.key,
        ).fetchone()

    def reserve(self, tokens, *, deadline=None):
        self.journal.tick()
        row = self.request()
        if row:
            if row["tokens"] != tokens:
                raise JournalBlocked("REPLAY_RESERVATION_CHANGED")
            if row["state"] == "sent":
                raise JournalBlocked("UNKNOWN_INFLIGHT_REQUEST")
            if row["state"] == "reserved":
                while True:
                    now = time.monotonic()
                    if self.abort_code:
                        return False, self.abort_code
                    remaining = self.config.max_seconds - (now - self.started)
                    if remaining <= 0:
                        return False, "RUN_DEADLINE"
                    if deadline is not None:
                        if now >= deadline:
                            return False, "CASE_DEADLINE"
                        remaining = min(remaining, deadline - now)
                    delay = self.next_request_at - now
                    if delay <= 0:
                        self.next_request_at = now + self.config.min_request_interval
                        break
                    self.stopped.wait(min(delay, remaining))
            return True, ""
        allowed, code = super().reserve(tokens, deadline=deadline)
        if allowed:
            with self.journal.db:
                self.journal.db.execute(
                    "INSERT INTO requests(arm,case_id,stage,position,tokens,state) VALUES (?,?,?,?,?,'reserved')",
                    (*self.key, tokens),
                )
        return allowed, code

    def rate_limited(self, retry_after):
        self.rate_limit_events += 1
        self.abort("RATE_LIMIT_CIRCUIT_OPEN")

    def abort(self, code):
        super().abort(code)
        with self.journal.db:
            self.journal.db.execute(
                "UPDATE arms SET abort=? WHERE name=?", (self.abort_code, self.arm)
            )


class JournalProvider:
    def __init__(self, provider, budget):
        self.provider, self.budget = provider, budget

    def complete(self, messages, *, timeout, max_output_tokens):
        b = self.budget
        db = b.journal.db
        row = b.request()
        if row is None:
            raise JournalBlocked("REQUEST_WITHOUT_RESERVATION")
        signature = fingerprint(
            {"messages": messages, "max_output_tokens": max_output_tokens}
        )
        if row["request_hash"] is not None and row["request_hash"] != signature:
            raise JournalBlocked("REPLAY_REQUEST_CHANGED")
        if row["state"] == "sent":
            raise JournalBlocked("UNKNOWN_INFLIGHT_REQUEST")
        if row["state"] == "done":
            receipt = json.loads(row["receipt"])
            if fingerprint(receipt) != row["receipt_hash"]:
                raise JournalBlocked("REQUEST_RECEIPT_CHANGED")
            b.replayed += 1
        else:
            now = b.journal.tick()
            with db:
                db.execute(
                    "UPDATE requests SET state='sent', request_hash=?, sent_at=?, timeout=? WHERE arm=? AND case_id=? AND stage=? AND position=?",
                    (signature, now, timeout, *b.key),
                )
            b.next_request_at = time.monotonic() + b.config.min_request_interval
            started = time.monotonic()
            try:
                reply = self.provider.complete(
                    messages, timeout=timeout, max_output_tokens=max_output_tokens
                )
                receipt = {"kind": "completion", "completion": asdict(reply)}
            except ProviderError as exc:
                receipt = {
                    "kind": "error",
                    "code": exc.code,
                    "retryable": exc.retryable,
                    "retry_after": exc.retry_after,
                }
            # Any other exception, crash or failed commit leaves state=sent.
            receipt["duration_ms"] = round((time.monotonic() - started) * 1000, 2)
            abort = ""
            if receipt["kind"] == "error":
                if receipt["code"] == "HTTP_429":
                    abort = "RATE_LIMIT_CIRCUIT_OPEN"
                elif receipt["code"] in {
                    "HTTP_400",
                    "HTTP_401",
                    "HTTP_402",
                    "HTTP_403",
                    "HTTP_404",
                    "HTTP_422",
                }:
                    abort = receipt["code"]
            if not abort and hasattr(b, "receipt_abort"):
                abort = b.receipt_abort(receipt)
            with db:
                db.execute(
                    "UPDATE requests SET state='done',receipt=?,receipt_hash=? WHERE arm=? AND case_id=? AND stage=? AND position=?",
                    (packed(receipt), fingerprint(receipt), *b.key),
                )
                if abort:
                    db.execute("UPDATE arms SET abort=? WHERE name=?", (abort, b.arm))
            if abort:
                b.abort(abort)
        b.consumed.add(b.key)
        b.position += 1
        if receipt["kind"] == "error":
            raise ProviderError(
                receipt["code"],
                retryable=receipt["retryable"],
                retry_after=receipt["retry_after"],
            )
        return Completion(**receipt["completion"])
