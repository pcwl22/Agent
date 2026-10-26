import json
import sqlite3
from types import SimpleNamespace

import pytest

from app.verification.provider import Completion, ProviderError
from app.verification.request_journal import RequestJournal, fingerprint
from scripts import probe_provider_stability as probe


@pytest.fixture
def experiment(tmp_path, monkeypatch):
    clock = SimpleNamespace(now=1900000000.0)
    monkeypatch.setattr(probe.time, "time", lambda: clock.now)
    monkeypatch.setattr(probe.time, "monotonic", lambda: clock.now)
    root = tmp_path / "run"
    plan = probe.prepare(root, {"site": 1, "requested_model": "synthetic"})
    return root, plan, clock


class Provider:
    def __init__(self, plan, clock, failures=None, wrong=None):
        self.plan, self.clock = plan, clock
        self.failures, self.wrong = failures or {}, wrong or {}
        self.calls = []

    def complete(self, messages, **kwargs):
        self.calls.append(kwargs)
        self.clock.now += 11
        index = len(self.calls)
        if index in self.failures:
            raise self.failures[index]
        task = next(t for t in self.plan["tasks"].values() if t["messages"] == messages)
        return Completion(
            self.wrong.get(index, json.dumps(task["expected"])),
            "synthetic",
            "test-response",
            "stop",
            {"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120},
        )


def run(experiment, provider, resume=False):
    root, plan, _ = experiment
    return probe.execute(root, provider, plan["provider"], resume=resume)


def analyze(experiment, suffix="analysis"):
    root, _, _ = experiment
    return probe.audit(root, root / suffix)


def test_balanced_pairs_preserve_inputs_and_extractable_targets(experiment):
    _, plan, _ = experiment
    assert len(plan["order"]) == 16 and len(plan["tasks"]) == 8
    for key, task in plan["tasks"].items():
        pair = [r for r in plan["order"] if r["task_id"] == key]
        assert sorted(r["timeout"] for r in pair) == [60, 120]
        assert task["requested_records"] == (3 if task["output"] == "small" else 48)
        assert task["document_characters"] > (
            60000 if task["context"] == "long" else 2900
        )
        for name, value in task["expected"].items():
            assert (
                f"Project {name} has verification code {value['code']}"
                in task["messages"][1]["content"]
            )
    assert (
        plan["tasks"]["r1-long-large"]["expected"]
        == plan["tasks"]["r1-short-large"]["expected"]
    )
    assert (
        plan["tasks"]["r1-short-large"]["expected"]
        != plan["tasks"]["r2-short-large"]["expected"]
    )


def test_full_collection_audits_timeouts_usage_and_exact_results(experiment):
    _, plan, clock = experiment
    provider = Provider(plan, clock)
    assert run(experiment, provider)["status"] == "finished"
    report = analyze(experiment)
    assert [r["timeout"] for r in provider.calls] == [
        r["timeout"] for r in plan["order"]
    ]
    assert all(r["max_output_tokens"] == 4096 for r in provider.calls)
    assert report["accounting"]["recorded_requests"] == 16
    assert report["accounting"]["known_prompt_tokens"] == 1600
    assert report["requests_linked_to_terminal_cases"] == 16
    assert all(
        c["pass_rate"] == 1 and c["recorded_latencies_seconds"] == [11, 11]
        for c in report["cells"].values()
    )
    with pytest.raises(ValueError, match="terminal collection"):
        run(experiment, provider, resume=True)
    assert len(provider.calls) == 16


@pytest.mark.parametrize("changed", ["provider", "plan", "snapshot"])
def test_frozen_identity_rejected_without_requests(experiment, changed):
    root, plan, clock = experiment
    provider = Provider(plan, clock)
    if changed == "provider":
        with pytest.raises(ValueError, match="provider differs"):
            probe.execute(root, provider, {})
    else:
        file = (
            root / "plan.json"
            if changed == "plan"
            else root / "code/scripts/probe_provider_stability.py"
        )
        file.write_text(file.read_text(encoding="utf-8") + "\n", encoding="utf-8")
        with pytest.raises(ValueError, match="changed|differs"):
            run(experiment, provider)
    assert provider.calls == []


@pytest.mark.parametrize(
    "codes",
    [
        ("TIMEOUT", "HTTP_503", "CONNECTION_ERROR"),
        ("INVALID_PROVIDER_RESPONSE", "TIMEOUT", "HTTP_502"),
    ],
)
def test_service_circuit_is_sticky_and_partial_rates_remain_unknown(experiment, codes):
    _, plan, clock = experiment
    provider = Provider(
        plan, clock, {i: ProviderError(c) for i, c in enumerate(codes, 1)}
    )
    record = run(experiment, provider)
    assert (
        record["status"] == "stopped"
        and record["reason"] == "SERVICE_ERROR_CIRCUIT_OPEN"
    )
    report = analyze(experiment)
    assert len(provider.calls) == report["accounting"]["unknown_usage_requests"] == 3
    assert all(c["pass_rate"] is None for c in report["cells"].values())
    with pytest.raises(ValueError, match="terminal collection"):
        run(experiment, provider, resume=True)
    assert len(provider.calls) == 3


@pytest.mark.parametrize(
    "code", ["HTTP_429", "HTTP_401", "RESPONSE_TOO_LARGE", "CONTEXT_REJECTED"]
)
def test_immediate_stops_have_atomic_receipts(experiment, code):
    _, plan, clock = experiment
    provider = Provider(plan, clock, {1: ProviderError(code)})
    result = run(experiment, provider)
    assert result["reason"] == (
        "RATE_LIMIT_CIRCUIT_OPEN" if code == "HTTP_429" else code
    )
    assert (
        analyze(experiment)["accounting"]["recorded_requests"]
        == len(provider.calls)
        == 1
    )


def test_wrong_json_does_not_count_as_transport_failure(experiment):
    _, plan, clock = experiment
    provider = Provider(
        plan, clock, wrong={1: '{"x":true}', 2: '{"x":1,"x":2}', 3: '{"x":NaN}'}
    )
    assert run(experiment, provider)["status"] == "finished"
    report = analyze(experiment)
    assert sum(c["passed"] for c in report["cells"].values()) == 13
    assert all(c["provider_errors"] == {} for c in report["cells"].values())
    assert report["accounting"]["known_usage_requests"] == 16


def test_saved_response_replays_without_a_second_network_request(
    experiment, monkeypatch
):
    _, plan, clock = experiment
    provider = Provider(plan, clock)
    original = RequestJournal.save_event
    monkeypatch.setattr(
        RequestJournal,
        "save_event",
        lambda *args: (_ for _ in ()).throw(KeyboardInterrupt()),
    )
    with pytest.raises(KeyboardInterrupt):
        run(experiment, provider)
    first = analyze(experiment, "interrupted-audit")
    assert first["receipt_only_requests"] == 1 and first["persisted_probes"] == 0
    monkeypatch.setattr(RequestJournal, "save_event", original)
    assert run(experiment, provider, resume=True)["status"] == "finished"
    report = analyze(experiment)
    assert len(provider.calls) == 16 and report["accounting"]["reservations"] == 16
    with sqlite3.connect(experiment[0] / "journal.sqlite3") as db:
        assert (
            json.loads(
                db.execute(
                    "SELECT event FROM cases WHERE case_id='probe-01'"
                ).fetchone()[0]
            )["replayed_requests"]
            == 1
        )


def test_unknown_inflight_blocks_recovery_without_resending(experiment):
    _, plan, clock = experiment
    provider = Provider(plan, clock, {1: KeyboardInterrupt()})
    with pytest.raises(KeyboardInterrupt):
        run(experiment, provider)
    assert (
        run(experiment, provider, resume=True)["reason"] == "UNKNOWN_INFLIGHT_REQUEST"
    )
    assert len(provider.calls) == 1
    report = analyze(experiment)
    assert (
        report["unknown_inflight"] == 1
        and report["accounting"]["recorded_requests"] == 0
    )


def test_echoed_credentials_are_never_committed(experiment):
    root, plan, clock = experiment
    secret = "test-secret-never-persist"
    provider = Provider(plan, clock, wrong={1: secret})
    assert (
        run(experiment, probe.SafeProvider(provider, [secret]))["reason"]
        == "CREDENTIAL_ECHO"
    )
    report = analyze(experiment)
    assert report["accounting"]["unknown_usage_requests"] == 1
    assert secret.encode() not in (root / "journal.sqlite3").read_bytes()


@pytest.mark.parametrize("target", ["event", "receipt", "stage", "accounting", "abort"])
def test_independent_audit_detects_rehashed_tampering(experiment, target):
    root, plan, clock = experiment
    run(experiment, Provider(plan, clock))
    with sqlite3.connect(root / "journal.sqlite3") as db:
        if target == "event":
            event = json.loads(
                db.execute(
                    "SELECT event FROM cases WHERE case_id='probe-01'"
                ).fetchone()[0]
            )
            event["outcome"]["passed"] = False
            db.execute(
                "UPDATE cases SET event=?,event_hash=? WHERE case_id='probe-01'",
                (json.dumps(event), fingerprint(event)),
            )
        elif target == "receipt":
            receipt = json.loads(
                db.execute(
                    "SELECT receipt FROM requests WHERE case_id='probe-01'"
                ).fetchone()[0]
            )
            receipt["completion"]["content"] = "{}"
            db.execute(
                "UPDATE requests SET receipt=?,receipt_hash=? WHERE case_id='probe-01'",
                (json.dumps(receipt), fingerprint(receipt)),
            )
        elif target == "stage":
            db.execute("UPDATE stages SET arm='other' WHERE case_id='probe-01'")
        elif target == "abort":
            db.execute("UPDATE arms SET abort='SERVICE_ERROR_CIRCUIT_OPEN'")
        else:
            record = probe.read(root / "collection.json")
            record["accounting"]["known_prompt_tokens"] += 1
            probe.atomic_json(root / "collection.json", record)
    with pytest.raises(ValueError):
        analyze(experiment)


def test_recovery_downtime_keeps_original_dispatch_budget(experiment, monkeypatch):
    _, plan, clock = experiment
    provider = Provider(plan, clock)
    original = RequestJournal.save_event
    monkeypatch.setattr(
        RequestJournal,
        "save_event",
        lambda *args: (_ for _ in ()).throw(KeyboardInterrupt()),
    )
    with pytest.raises(KeyboardInterrupt):
        run(experiment, provider)
    monkeypatch.setattr(RequestJournal, "save_event", original)
    clock.now += 2350
    result = run(experiment, provider, resume=True)
    assert result["reason"] == "RUN_DEADLINE" and len(provider.calls) == 1
    report = analyze(experiment)
    assert report["persisted_probes"] == 1 and report["receipt_only_requests"] == 0
