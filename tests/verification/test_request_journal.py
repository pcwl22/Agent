import json
import sqlite3
import subprocess
import sys
import time
from dataclasses import replace

import pytest

from _budget import wide_settings
from verification.baseline import RunConfig
from verification.durable_runner import run_durable
from verification.provider import Completion, ProviderError
from verification.request_journal import (
    JournalBlocked,
    JournalBudget,
    JournalProvider,
    RequestJournal,
    writer_lock,
)
from eval.contract_nli.prepare import write_split


class Provider:
    def __init__(self):
        self.calls = 0

    def complete(self, messages, **kwargs):
        self.calls += 1
        system = messages[0]["content"]
        if '"Adjudication"' in system:
            action = {
                "kind": "adjudication",
                "candidate": "review",
                "outcome": "needs_review",
                "reason": "Unresolved.",
            }
        elif '"Assessment"' in system:
            action = {
                "kind": "assessment",
                "proposal": {"outcome": "needs_review", "reason": "Unresolved."},
            }
        else:
            action = {"kind": "review", "reason": "Unresolved."}
        return Completion(
            json.dumps(action),
            "fake",
            "id",
            "stop",
            {"prompt_tokens": 10, "completion_tokens": 5},
        )


@pytest.fixture
def prepared(dataset, tmp_path):
    write_split(tmp_path, "data", dataset)
    return tmp_path / "data/inputs.jsonl", tmp_path / "run"


def config():
    return RunConfig(concurrency=1, max_rate_limit_events=1, min_request_interval=0)


def run(prepared, provider, **kwargs):
    return run_durable(
        *prepared,
        provider=provider,
        public_provider={},
        config=kwargs.pop("config", config()),
        settings=wide_settings(),
        document_ids=("1",),
        **kwargs,
    )


def test_finished_run_reused_without_calls_and_same_initial(prepared):
    provider = Provider()
    first = run(prepared, provider)
    assert first["status"] == "finished"
    assert provider.calls == 15
    assert first["accounting"]["recorded_requests"] == 15
    from scripts.inspect_request_journal import inspect

    before = (prepared[1] / "journal.sqlite3").read_bytes()
    audit = inspect(prepared[1] / "journal.sqlite3")
    assert audit["receipt_integrity"] == "passed"
    assert audit["accounting"]["recorded_requests"] == 15
    assert (prepared[1] / "journal.sqlite3").read_bytes() == before
    second = run(prepared, provider, resume=True)
    assert second == first
    assert provider.calls == 15
    root = prepared[1]
    initial = [
        json.loads(s) for s in (root / "initial/events.jsonl").read_text().splitlines()
    ]
    from verification.adjudication import event_hash

    for arm in ("self", "reviewer"):
        events = [
            json.loads(s)
            for s in (root / arm / "events.jsonl").read_text().splitlines()
        ]
        assert [e["initial_event_sha256"] for e in events] == [
            event_hash(e) for e in initial
        ]


def test_saved_response_replayed_after_case_commit_interruption(prepared, monkeypatch):
    original = RequestJournal.save_event
    fired = False

    def crash(journal, arm, case_id, event):
        nonlocal fired
        if arm == "self" and not fired:
            fired = True
            raise KeyboardInterrupt
        return original(journal, arm, case_id, event)

    provider = Provider()
    monkeypatch.setattr(RequestJournal, "save_event", crash)
    with pytest.raises(KeyboardInterrupt):
        run(prepared, provider)
    assert provider.calls == 5
    assert (
        json.loads((prepared[1] / "experiment.json").read_text())["status"]
        == "interrupted"
    )
    monkeypatch.setattr(RequestJournal, "save_event", original)
    result = run(prepared, provider, resume=True)
    assert result["status"] == "finished"
    assert provider.calls == 15
    assert result["accounting"]["recorded_requests"] == 15
    first = json.loads((prepared[1] / "self/events.jsonl").read_text().splitlines()[0])
    assert first["durable_recovery"] == {"replayed_requests": 2, "new_requests": 0}


def test_unknown_inflight_never_resent(prepared):
    class Crash(Provider):
        def complete(self, *args, **kwargs):
            super().complete(*args, **kwargs)
            raise KeyboardInterrupt

    provider = Crash()
    with pytest.raises(KeyboardInterrupt):
        run(prepared, provider)
    assert provider.calls == 1
    result = run(prepared, provider, resume=True)
    assert result["status"] == "blocked"
    assert result["reason"] == "UNKNOWN_INFLIGHT_REQUEST"
    assert result["accounting"]["unknown_inflight"] == 1
    assert result["accounting"]["recorded_requests"] == 0
    assert provider.calls == 1


def test_first_429_stops_arms_and_survives_restart(prepared):
    class Limited(Provider):
        def complete(self, *args, **kwargs):
            if self.calls == 4:
                self.calls += 1
                raise ProviderError("HTTP_429", retryable=True)
            return super().complete(*args, **kwargs)

    provider = Limited()
    first = run(prepared, provider)
    assert first["status"] == "stopped"
    assert first["reason"] == "RATE_LIMIT_CIRCUIT_OPEN"
    assert first["arms"]["reviewer"]["persisted_cases"] == 0
    assert provider.calls == 5
    result = run(prepared, provider, resume=True)
    assert result == first
    assert provider.calls == 5


def test_config_change_rejected_before_calls(prepared):
    provider = Provider()
    run(prepared, provider)
    with pytest.raises(JournalBlocked, match="IDENTITY"):
        run(prepared, provider, resume=True, config=replace(config(), max_calls=999))
    assert provider.calls == 15


def test_expired_original_deadline_not_reset(prepared, monkeypatch):
    original = RequestJournal.save_event

    def crash(*args, **kwargs):
        original(*args, **kwargs)
        raise KeyboardInterrupt

    provider = Provider()
    monkeypatch.setattr(RequestJournal, "save_event", crash)
    with pytest.raises(KeyboardInterrupt):
        run(prepared, provider)
    monkeypatch.setattr(RequestJournal, "save_event", original)
    with sqlite3.connect(prepared[1] / "journal.sqlite3") as db:
        db.execute("UPDATE arms SET started=started-4000")
    result = run(prepared, provider, resume=True)
    assert result["status"] == "stopped"
    assert result["reason"] == "RUN_DEADLINE"
    assert provider.calls == 1


def test_budget_and_request_replay_identity(tmp_path):
    path = tmp_path / "j.sqlite3"
    provider = Provider()
    messages = [{"role": "system", "content": "test"}]
    for turn in range(2):
        journal = RequestJournal(path, {"test": True})
        try:
            b = JournalBudget(
                replace(config(), max_calls=1, max_reserved_tokens=50),
                journal,
                "initial",
            )
            b.case("case")
            b.start_stage("stage")
            assert b.reserve(50) == (True, "")
            p = JournalProvider(provider, b)
            p.complete(messages, timeout=1, max_output_tokens=1)
            assert b.calls == 1 and b.reserved == 50
            assert b.reserve(1) == (False, "RUN_BUDGET_EXCEEDED")
            assert b.replayed == turn
        finally:
            journal.close()
    assert provider.calls == 1
    journal = RequestJournal(path, {"test": True})
    try:
        b = JournalBudget(config(), journal, "initial")
        b.case("case")
        b.start_stage("stage")
        assert b.reserve(50)[0]
        with pytest.raises(JournalBlocked, match="REQUEST_CHANGED"):
            JournalProvider(provider, b).complete(
                [{"role": "system", "content": "changed"}],
                timeout=1,
                max_output_tokens=1,
            )
    finally:
        journal.close()


def test_reserved_not_sent_can_continue(tmp_path):
    path = tmp_path / "j.sqlite3"
    journal = RequestJournal(path, {})
    b = JournalBudget(config(), journal, "initial")
    b.case("c")
    b.start_stage("s")
    b.reserve(20)
    assert journal.accounting()["not_sent"] == 1
    journal.close()
    journal = RequestJournal(path, {})
    try:
        journal.check_inflight()
        b = JournalBudget(config(), journal, "initial")
        b.case("c")
        b.start_stage("s")
        assert b.reserve(20)[0]
        provider = Provider()
        JournalProvider(provider, b).complete(
            [{"role": "system", "content": "test"}], timeout=1, max_output_tokens=1
        )
        assert provider.calls == 1 and b.calls == 1
        assert journal.accounting()["not_sent"] == 0
    finally:
        journal.close()


def test_single_writer_lock(tmp_path):
    with (
        writer_lock(tmp_path / "writer.lock"),
        pytest.raises(OSError),
        writer_lock(tmp_path / "writer.lock"),
    ):
        pytest.fail("second writer entered")


@pytest.mark.parametrize("point", ["send", "receipt"])
def test_actual_process_exit_with_no_finally(prepared, point):
    program = """
import json, os, sys
from pathlib import Path
from verification.adjudication import AdjudicationConfig
from verification.agent import AgentConfig
from verification.baseline import RunConfig
from verification.durable_runner import run_durable
from verification.provider import Completion
from verification.request_journal import RequestJournal
class P:
    def complete(self, messages, **kwargs):
        if sys.argv[3]=='send': os._exit(23)
        return Completion(json.dumps({'kind':'review','reason':'Unresolved.'}),'fake','id','stop',{'prompt_tokens':10,'completion_tokens':5})
if sys.argv[3]=='receipt':
    RequestJournal.save_event=lambda *a,**k:os._exit(23)
run_durable(Path(sys.argv[1]),Path(sys.argv[2]),provider=P(),public_provider={},config=RunConfig(concurrency=1,max_rate_limit_events=1,min_request_interval=0),settings=AdjudicationConfig(initial=AgentConfig(max_seconds=3600),assessment=AgentConfig(max_steps=4,max_model_calls=6,max_seconds=3600),adjudication=AgentConfig(max_steps=1,max_model_calls=2,max_reserved_tokens=200000,max_seconds=3600)),document_ids=('1',))
"""
    child = subprocess.run(
        [sys.executable, "-c", program, str(prepared[0]), str(prepared[1]), point],
        capture_output=True,
        timeout=30,
        check=False,
    )
    assert child.returncode == 23, child.stderr.decode(errors="replace")
    provider = Provider()
    result = run(prepared, provider, resume=True)
    if point == "send":
        assert result["reason"] == "UNKNOWN_INFLIGHT_REQUEST"
        assert provider.calls == 0
    else:
        assert result["status"] == "finished"
        assert provider.calls == 14
        assert result["accounting"]["recorded_requests"] == 15


def test_multistep_tool_history_rebuilt_without_duplicate_request(
    prepared, monkeypatch
):
    class ToolProvider(Provider):
        def complete(self, messages, **kwargs):
            if self.calls == 0:
                self.calls += 1
                return Completion(
                    json.dumps(
                        {
                            "kind": "tool",
                            "request": {"operation": "read_document", "length": 8000},
                        }
                    ),
                    "fake",
                    "id",
                    "stop",
                    None,
                )
            return super().complete(messages, **kwargs)

    original = JournalBudget.reserve
    fired = False

    def crash(b, *args, **kwargs):
        nonlocal fired
        if b.arm == "initial" and b.position == 1 and not fired:
            fired = True
            raise KeyboardInterrupt
        return original(b, *args, **kwargs)

    monkeypatch.setattr(JournalBudget, "reserve", crash)
    provider = ToolProvider()
    with pytest.raises(KeyboardInterrupt):
        run(prepared, provider)
    assert provider.calls == 1
    monkeypatch.setattr(JournalBudget, "reserve", original)
    result = run(prepared, provider, resume=True)
    assert result["status"] == "finished"
    assert provider.calls == 16
    first = json.loads(
        (prepared[1] / "initial/events.jsonl").read_text().splitlines()[0]
    )
    assert len(first["tool_calls"]) == 1
    assert first["durable_recovery"] == {"replayed_requests": 1, "new_requests": 1}


def test_global_spacing_and_stage_deadline_survive_reopen(tmp_path):
    path = tmp_path / "j.sqlite3"
    cfg = replace(config(), min_request_interval=0.15)
    journal = RequestJournal(path, {})
    b = JournalBudget(cfg, journal, "initial")
    b.case("c")
    started = b.start_stage("s")
    assert b.reserve(10)[0]
    JournalProvider(Provider(), b).complete(
        [{"role": "system", "content": "test"}], timeout=1, max_output_tokens=1
    )
    journal.close()
    journal = RequestJournal(path, {})
    try:
        same = JournalBudget(cfg, journal, "initial")
        same.case("c")
        assert abs(same.start_stage("s") - started) < 0.05
        next_arm = JournalBudget(cfg, journal, "self")
        next_arm.case("c")
        next_arm.start_stage("s")
        assert next_arm.next_request_at > time.monotonic()
        assert next_arm.reserve(10)[0]
        last = journal.db.execute("SELECT MAX(sent_at) FROM requests").fetchone()[0]
        assert time.time() - last >= 0.14
    finally:
        journal.close()


def test_receipt_corruption_detected_before_new_network(prepared):
    provider = Provider()
    run(prepared, provider)
    with sqlite3.connect(prepared[1] / "journal.sqlite3") as db:
        db.execute("UPDATE requests SET receipt_hash='changed'")
    result = run(prepared, provider, resume=True)
    assert result["status"] == "blocked"
    assert result["reason"] == "REQUEST_RECEIPT_CHANGED"
    assert provider.calls == 15


def test_429_committed_before_case_or_in_memory_abort(prepared, monkeypatch):
    class Limited(Provider):
        def complete(self, *args, **kwargs):
            self.calls += 1
            raise ProviderError("HTTP_429", retryable=True)

    original = JournalBudget.abort

    def crash(*args, **kwargs):
        raise KeyboardInterrupt

    monkeypatch.setattr(JournalBudget, "abort", crash)
    provider = Limited()
    with pytest.raises(KeyboardInterrupt):
        run(prepared, provider)
    monkeypatch.setattr(JournalBudget, "abort", original)
    result = run(prepared, provider, resume=True)
    assert result["reason"] == "RATE_LIMIT_CIRCUIT_OPEN"
    assert result["accounting"]["recorded_requests"] == 1
    assert result["accounting"]["unknown_usage_requests"] == 1
    assert provider.calls == 1


def test_invalid_usage_remains_unknown_and_clock_rollback_blocks(tmp_path):
    class MissingUsage(Provider):
        def complete(self, *args, **kwargs):
            return replace(
                super().complete(*args, **kwargs), usage={"prompt_tokens": None}
            )

    path = tmp_path / "j.sqlite3"
    journal = RequestJournal(path, {})
    b = JournalBudget(config(), journal, "initial")
    b.case("c")
    b.start_stage("s")
    b.reserve(10)
    JournalProvider(MissingUsage(), b).complete(
        [{"role": "system", "content": "test"}], timeout=1, max_output_tokens=1
    )
    assert journal.accounting()["known_prompt_tokens"] is None
    assert journal.accounting()["unknown_usage_requests"] == 1
    with journal.db:
        journal.db.execute(
            "UPDATE meta SET value=? WHERE key='clock'", (str(time.time() + 3600),)
        )
    journal.close()
    with pytest.raises(JournalBlocked, match="CLOCK"):
        RequestJournal(path, {})
