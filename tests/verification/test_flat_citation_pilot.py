"""Frozen gated collection, actual plain wire, stop and independent replay checks."""

import json
import sqlite3
from itertools import count
from pathlib import Path

import pytest
from test_direct_action_chain import fast_budget, pilot_dataset
from test_flat_citations import action

from app.verification.provider import Completion, ProviderConfig, ProviderError
from scripts import run_flat_citation_pilot as pilot
from scripts import run_scoped_fulltext_pilot as baseline


@pytest.fixture
def prepared(tmp_path, monkeypatch):
    dataset, tasks = pilot_dataset(tmp_path, count=6)
    source, root = tmp_path / "prior", tmp_path / "flat"
    config = ProviderConfig(
        "https://site2.example/v1/chat/completions", "grok-4.3", "private-flat-key", 2
    )
    profiles = {2: config}
    baseline.catalog(
        source,
        profiles,
        lambda p, **kw: {
            **baseline.identity(p),
            "status": "ok",
            "error_code": None,
            "models": ["grok-4.3"],
        },
    )
    baseline.prepare(source, dataset, profiles)
    pilot.prepare(root, source, config)
    fast_budget(monkeypatch)
    clock = count(2000000000, 10)

    def tick(self):
        value = next(clock)
        with self.db:
            self.db.execute(
                "INSERT OR REPLACE INTO meta VALUES ('clock', ?)", (str(value),)
            )
        return value

    monkeypatch.setattr(pilot.RequestJournal, "tick", tick)
    return root, config, [pilot.smoke_task(), *tasks]


def factory(sequence, sent):
    queue = list(sequence)

    class Fake:
        def __init__(self, config, observer, response_format):
            assert response_format == {"type": "json_object"}
            self.observer = observer

        def complete(self, messages, **kwargs):
            sent.append(messages)
            self.observer({"event": "request_started"})
            item = queue.pop(0)
            if isinstance(item, BaseException):
                if isinstance(item, ProviderError):
                    self.observer({"event": "failure", "error_code": item.code})
                raise item
            self.observer({"event": "decoded"})
            return Completion(
                json.dumps(item),
                "offline",
                "offline",
                "stop",
                {"prompt_tokens": 10, "completion_tokens": 5},
            )

    return Fake


def test_all_seven_frozen_before_collection_gold_closed_then_twice_replayed(
    prepared, monkeypatch
):
    root, profile, tasks = prepared
    sent, original = [], Path.read_bytes

    def no_gold(path):
        assert path.name != "gold.jsonl"
        return original(path)

    with monkeypatch.context() as guard:
        guard.setattr(Path, "read_bytes", no_gold)
        state = pilot.execute(root, profile, factory([action(t) for t in tasks], sent))
    assert state["status"] == "finished" and len(sent) == 7
    summary = pilot.audit(root, root / "analysis")
    assert (
        summary["smoke_gate_passed"]
        and summary["public_completed"]
        == summary["label_correct"]
        == summary["joint_exact_correct"]
        == 6
    )
    assert (
        summary["accounting"]["recorded_requests"] == 7
        and summary["api_calls_in_audit"] == 0
    )
    assert summary == pilot.audit(root, root / "recheck")
    with pytest.raises(ValueError, match="never resend"):
        pilot.execute(root, profile, factory([], sent))
    assert len(sent) == 7


def test_failed_short_gate_stops_public_without_repair(prepared):
    root, profile, _ = prepared
    sent = []
    state = pilot.execute(
        root, profile, factory([{"kind": "decision", "answer": action()}], sent)
    )
    assert len(sent) == 1 and state["reason"] == "SHORT_PROTOCOL_GATE_FAILED"
    report = pilot.audit(root, root / "analysis")
    assert not report["smoke_gate_passed"] and report["public_cases_collected"] == 0
    assert report["metrics"]["status_counts"] == {"missing": 6}


@pytest.mark.parametrize("code", ["HTTP_429", "HTTP_401", "CREDENTIAL_ECHO"])
def test_first_stop_is_sticky_and_missing_public_keeps_denominator(prepared, code):
    root, profile, tasks = prepared
    sent = []
    pilot.execute(root, profile, factory([action(tasks[0]), ProviderError(code)], sent))
    report = pilot.audit(root, root / "analysis")
    assert report["metrics"]["status_counts"] == {"failed": 1, "missing": 5}
    assert len(sent) == 2 and report["accounting"]["unknown_usage_requests"] == 1


def test_three_service_errors_stop_later_public_cases(prepared):
    root, profile, tasks = prepared
    sent = []
    pilot.execute(
        root,
        profile,
        factory(
            [
                action(tasks[0]),
                ProviderError("TIMEOUT"),
                ProviderError("HTTP_500"),
                ProviderError("HTTP_500"),
            ],
            sent,
        ),
    )
    report = pilot.audit(root, root / "analysis")
    assert report["reason"] == "SERVICE_ERROR_CIRCUIT_OPEN" and len(sent) == 4
    assert report["metrics"]["status_counts"] == {"failed": 3, "missing": 3}


def test_unknown_interrupt_cannot_be_resent(prepared):
    root, profile, _ = prepared
    sent = []
    with pytest.raises(KeyboardInterrupt):
        pilot.execute(root, profile, factory([KeyboardInterrupt()], sent))
    assert pilot.read(root / "collection.json")["accounting"]["unknown_inflight"] == 1
    with pytest.raises(ValueError, match="never resend"):
        pilot.execute(root, profile, factory([], sent))
    with pytest.raises(ValueError, match="incomplete collection"):
        pilot.audit(root, root / "analysis")
    assert len(sent) == 1


@pytest.mark.parametrize("mutation", ["binding", "prompt", "quote"])
def test_audit_rejects_rehashed_wire_or_event_tampering(prepared, mutation):
    root, profile, tasks = prepared
    pilot.execute(root, profile, factory([action(t) for t in tasks], []))
    if mutation == "binding":
        path = next(
            p
            for p in (root / "wire").glob("*.json")
            if not p.name.endswith(".events.json")
        )
        wire = pilot.read(path)
        wire["binding"]["body_options"] = {"tools": ["fake"]}
        wire["binding_sha256"] = pilot.fingerprint(wire["binding"])
        pilot.atomic_json(path, wire)
    else:
        with sqlite3.connect(root / "journal.sqlite3") as db:
            rowid, content = db.execute(
                "SELECT rowid,event FROM cases ORDER BY rowid LIMIT 1"
            ).fetchone()
            event = json.loads(content)
            if mutation == "prompt":
                event["transcript"][1]["content"] = "{}"
            else:
                event["protocol_output"]["citations"][0]["quote"] = "invented"
            db.execute(
                "UPDATE cases SET event=?,event_hash=? WHERE rowid=?",
                (json.dumps(event), pilot.fingerprint(event), rowid),
            )
    with pytest.raises(ValueError):
        pilot.audit(root, root / "analysis")


def test_actual_chat_transport_sends_plain_json_without_native_options(
    prepared, monkeypatch
):
    root, profile, tasks = prepared
    queue, sent = iter([action(t) for t in tasks]), []

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def read(self, n):
            return json.dumps(
                {
                    "model": "offline",
                    "choices": [
                        {
                            "finish_reason": "stop",
                            "message": {"content": json.dumps(next(queue))},
                        }
                    ],
                    "usage": {"prompt_tokens": 10, "completion_tokens": 5},
                }
            ).encode()

    class Opener:
        def open(self, request, timeout):
            sent.append(json.loads(request.data))
            return Response()

    monkeypatch.setattr(
        "app.verification.provider.build_opener", lambda *args: Opener()
    )
    pilot.execute(root, profile)
    assert len(sent) == 7
    assert all(
        r["response_format"] == {"type": "json_object"}
        and "tools" not in r
        and "tool_choice" not in r
        for r in sent
    )
    assert pilot.audit(root, root / "analysis")["public_completed"] == 6


def test_current_source_drift_prevents_request(prepared, monkeypatch):
    root, profile, _ = prepared
    monkeypatch.setattr(pilot, "sources", dict)
    with pytest.raises(ValueError, match="current sources changed"):
        pilot.execute(root, profile, factory([], []))
    assert not (root / "collection.json").exists()


def test_real_decoded_credential_echo_is_sanitized_stopped_and_auditable(
    prepared, monkeypatch
):
    root, profile, _ = prepared
    sent = []

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def read(self, n):
            return json.dumps(
                {
                    "choices": [
                        {
                            "finish_reason": "stop",
                            "message": {"content": profile.api_key},
                        }
                    ]
                }
            ).encode()

    class Opener:
        def open(self, request, timeout):
            sent.append(True)
            return Response()

    monkeypatch.setattr(
        "app.verification.provider.build_opener", lambda *args: Opener()
    )
    state = pilot.execute(root, profile)
    assert state["reason"] == "CREDENTIAL_ECHO" and len(sent) == 1
    result = pilot.audit(root, root / "analysis")
    assert (
        result["reason"] == "CREDENTIAL_ECHO" and result["public_cases_collected"] == 0
    )
    assert result == pilot.audit(root, root / "recheck")
    assert not any(
        profile.api_key.encode() in p.read_bytes()
        for p in root.rglob("*")
        if p.is_file()
    )


def test_model_family_guard_runs_before_preparation(prepared):
    root, profile, _ = prepared
    with pytest.raises(ValueError):
        pilot.prepare(
            root.parent / "forbidden",
            Path("unused"),
            ProviderConfig(profile.endpoint, "mistral-small-latest", "private", 2),
        )
    assert not (root.parent / "forbidden").exists()
