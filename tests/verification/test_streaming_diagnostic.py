"""Actual SSE/controller/journal diagnostic, only two scheduled requests."""

import json
from types import SimpleNamespace

import pytest
from test_flat_citation_pilot import prepared
from test_flat_citations import action
from test_glm_single_source_pilot import glm_prepared
from test_streaming_provider import chunk, event, successful

from app.verification import single_stream as stream
from app.verification import streaming_provider as transport
from scripts import run_flat_citation_pilot as pilot

__all__ = ["glm_prepared", "prepared"]


@pytest.fixture
def prepared_stream(glm_prepared):
    old, _, source, glm, _, tasks = glm_prepared
    root = old.parent / "stream"
    plan = pilot.prepare(root, source, glm, source_protocol=stream.VERSION)
    previous = pilot.read(old / "plan.json")
    assert plan["inputs_sha256"] == previous["inputs_sha256"]
    assert (
        plan["provider"]["transport"]["prompt_sha256"]
        == previous["provider"]["transport"]["prompt_sha256"]
    )
    assert (
        plan["planned_case_ids"] == plan["case_ids"][:2]
        and plan["config"]["max_calls"] == 2
    )
    return root, glm, tasks


def opener(monkeypatch, sequences):
    responses = iter(sequences)
    sent = []

    class Response:
        status = 200
        fp = SimpleNamespace(
            raw=SimpleNamespace(_sock=SimpleNamespace(settimeout=lambda n: None))
        )

        def __init__(self, sequence):
            self.headers = {"Content-Type": "text/event-stream"}
            self.queue = iter(sequence)

        def __enter__(self):
            return self

        def __exit__(self, *a):
            pass

        def read1(self, n):
            item = next(self.queue, b"")
            if isinstance(item, BaseException):
                raise item
            return item

    class Opener:
        def open(self, request, timeout):
            sent.append(json.loads(request.data))
            return Response(next(responses))

    monkeypatch.setattr(transport, "build_opener", lambda *args: Opener())
    return sent


def test_two_scheduled_cases_complete_strictly_and_audit_without_network(
    prepared_stream, monkeypatch
):
    root, profile, tasks = prepared_stream
    sent = opener(monkeypatch, [successful(json.dumps(action(t))) for t in tasks[:2]])
    state = pilot.execute(root, profile)
    assert state["status"] == "finished" and len(sent) == 2
    assert all(
        r["stream"] is True and r["stream_options"]["include_usage"] for r in sent
    )
    summary = pilot.audit(root, root / "analysis")
    assert summary["planned_public_cases"] == summary["public_completed"] == 1
    assert summary["metrics"]["status_counts"] == {"completed": 1, "missing": 5}
    assert summary == pilot.audit(root, root / "recheck")
    with pytest.raises(ValueError, match="never resend"):
        pilot.execute(root, profile)
    assert len(sent) == 2


def test_short_incomplete_stream_blocks_public_and_does_not_save_partial(
    prepared_stream, monkeypatch
):
    root, profile, _ = prepared_stream
    sent = opener(monkeypatch, [[event(chunk('{"partial":true'))]])
    state = pilot.execute(root, profile, factory=transport.StreamingChatProvider)
    assert state["reason"] == "SHORT_PROTOCOL_GATE_FAILED" and len(sent) == 1
    report = pilot.audit(root, root / "analysis")
    assert report["metrics"]["status_counts"] == {"missing": 6}
    assert not any(
        b'"partial"' in p.read_bytes() for p in root.rglob("*") if p.is_file()
    )


def test_long_heartbeat_timeout_keeps_delivery_failed_and_records_phases(
    prepared_stream, monkeypatch
):
    root, profile, tasks = prepared_stream
    sent = opener(
        monkeypatch,
        [successful(json.dumps(action(tasks[0]))), [b":keepalive\n\n", TimeoutError()]],
    )
    pilot.execute(root, profile, factory=transport.StreamingChatProvider)
    report = pilot.audit(root, root / "analysis")
    assert len(sent) == 2 and report["public_completed"] == 0
    assert report["metrics"]["status_counts"] == {"failed": 1, "missing": 5}
    traces = [pilot.read(p) for p in (root / "wire").glob("*.events.json")]
    timeout = next(t for t in traces if t[-1]["event"] == "failure")
    assert any(e["event"] == "stream_first_bytes" for e in timeout)
    assert not any(e["event"] == "stream_first_content" for e in timeout)


def test_completed_transport_invalid_quote_is_not_a_valid_answer(
    prepared_stream, monkeypatch
):
    root, profile, tasks = prepared_stream
    bad = action(tasks[1])
    bad["citations"][0]["quote"] = "invented source"
    opener(
        monkeypatch,
        [successful(json.dumps(action(tasks[0]))), successful(json.dumps(bad))],
    )
    pilot.execute(root, profile, factory=transport.StreamingChatProvider)
    report = pilot.audit(root, root / "analysis")
    assert report["public_completed"] == 0 and report["metrics"]["status_counts"] == {
        "failed": 1,
        "missing": 5,
    }
    saved = pilot.read(root / "analysis/requests.json")
    assert saved[1]["decision"]["reason"] == "INVALID_FINAL_DECISION"


@pytest.mark.parametrize("mutation", ["phase", "secret_field", "time", "counter"])
def test_closed_telemetry_audit_rejects_rehashed_trace_tampering(
    prepared_stream, monkeypatch, mutation
):
    root, profile, tasks = prepared_stream
    opener(monkeypatch, [successful(json.dumps(action(t))) for t in tasks[:2]])
    pilot.execute(root, profile, factory=transport.StreamingChatProvider)
    target = next((root / "wire").glob("*.events.json"))
    trace = pilot.read(target)
    if mutation == "phase":
        trace[2]["event"] = "unknown_stream_signal"
    elif mutation == "secret_field":
        trace[2]["content"] = "not telemetry"
    elif mutation == "time":
        trace[-1]["elapsed_ms"] = -1
    else:
        next(e for e in trace if e["event"] == "stream_complete")["bytes_read"] = -1
    pilot.atomic_json(target, trace)
    with pytest.raises(ValueError):
        pilot.audit(root, root / "analysis")


def test_unknown_interrupt_never_resends(prepared_stream, monkeypatch):
    root, profile, _ = prepared_stream
    sent = opener(monkeypatch, [[KeyboardInterrupt()]])
    with pytest.raises(KeyboardInterrupt):
        pilot.execute(root, profile, factory=transport.StreamingChatProvider)
    with pytest.raises(ValueError, match="never resend"):
        pilot.execute(root, profile)
    assert (
        len(sent) == 1
        and pilot.read(root / "collection.json")["accounting"]["unknown_inflight"] == 1
    )
