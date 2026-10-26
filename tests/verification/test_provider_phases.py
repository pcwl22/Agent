import io
import json
import sqlite3
from types import SimpleNamespace
from urllib.error import HTTPError

import pytest

from app.verification import provider as transport
from app.verification.provider import (
    ChatProvider,
    Completion,
    ProviderConfig,
    ProviderError,
)
from app.verification.request_journal import RequestJournal, fingerprint
from scripts import probe_provider_phases as phases
from scripts import probe_provider_stability as base

CONFIG = ProviderConfig(
    "https://example.test/v1/chat/completions", "synthetic", "fake-private", 1
)


class Response(io.BytesIO):
    status = 200

    def __init__(
        self,
        clock,
        body=b'{"choices":[{"message":{"content":"{}"},"finish_reason":"stop"}]}',
        failure=None,
    ):
        super().__init__(body)
        self.clock, self.failure = clock, failure

    def read(self, size=-1):
        self.clock.now += 3
        if self.failure:
            raise self.failure
        return super().read(size)


def chat(
    monkeypatch, *, open_failure=None, read_failure=None, body=None, observer=None
):
    clock = SimpleNamespace(now=0)
    monkeypatch.setattr(transport.time, "monotonic", lambda: clock.now)
    response = Response(
        clock, failure=read_failure, **({"body": body} if body is not None else {})
    )

    def open_request(*args, **kwargs):
        clock.now += 2
        if open_failure:
            raise open_failure
        return response

    monkeypatch.setattr(
        transport, "build_opener", lambda *args: SimpleNamespace(open=open_request)
    )
    events = []
    return ChatProvider(CONFIG, observer=observer or events.append), events, response


def test_success_timing_uses_headers_and_full_body_not_token_latency(monkeypatch):
    client, events, response = chat(monkeypatch)
    assert client.complete([], timeout=60, max_output_tokens=100).content == "{}"
    assert [e["elapsed_ms"] for e in events] == [0, 2000, 5000, 5000]
    assert list(phases.validate_events(events)) == [
        "request_started",
        "response_headers",
        "response_body",
        "decoded",
    ]
    assert response.closed


@pytest.mark.parametrize("point", ["headers", "body"])
def test_timeout_phase_distinguishes_missing_headers_and_partial_body(
    monkeypatch, point
):
    client, events, response = chat(
        monkeypatch,
        **{"open_failure" if point == "headers" else "read_failure": TimeoutError()},
    )
    with pytest.raises(ProviderError, match="TIMEOUT"):
        client.complete([], timeout=60, max_output_tokens=100)
    assert events[-1]["failed_phase"] == (
        "awaiting_headers" if point == "headers" else "reading_body"
    )
    phases.validate_events(events)
    if point == "body":
        assert response.closed and "response_body" not in [e["event"] for e in events]


@pytest.mark.parametrize("status", [400, 401, 429, 503, 302])
def test_http_failure_trace_does_not_include_error_body(monkeypatch, status):
    client, events, _ = chat(
        monkeypatch,
        open_failure=HTTPError(
            CONFIG.endpoint,
            status,
            "fake-private",
            {},
            io.BytesIO(b"fake-private context"),
        ),
    )
    with pytest.raises(ProviderError):
        client.complete([], timeout=60, max_output_tokens=100)
    assert events[-1]["failed_phase"] == (
        "reading_error_body" if status == 400 else "http_error_status"
    )
    assert "fake-private" not in json.dumps(events)
    phases.validate_events(events)


def test_timeout_reading_http_400_excerpt_is_structured(monkeypatch):
    clock = SimpleNamespace(now=0)
    body = Response(clock, failure=TimeoutError())
    client, events, _ = chat(
        monkeypatch, open_failure=HTTPError(CONFIG.endpoint, 400, "", {}, body)
    )
    with pytest.raises(ProviderError, match="TIMEOUT"):
        client.complete([], timeout=60, max_output_tokens=100)
    assert events[-1]["failed_phase"] == "reading_error_body" and body.closed
    phases.validate_events(events)


@pytest.mark.parametrize(
    "body,code",
    [
        (b"not JSON", "INVALID_PROVIDER_RESPONSE"),
        (b"x" * (2 * 1024 * 1024 + 1), "RESPONSE_TOO_LARGE"),
    ],
    ids=["decode", "oversize"],
)
def test_decode_and_size_failures_keep_phase_boundaries(monkeypatch, body, code):
    client, events, _ = chat(monkeypatch, body=body)
    with pytest.raises(ProviderError, match=code):
        client.complete([], timeout=60, max_output_tokens=100)
    phases.validate_events(events)


def test_observer_failure_fails_closed_without_echoing_callback_message(monkeypatch):
    def fail(event):
        raise ValueError("fake-private")

    client, _, _ = chat(monkeypatch, observer=fail)
    with pytest.raises(RuntimeError, match="TRANSPORT_OBSERVER_FAILED") as exc:
        client.complete([], timeout=60, max_output_tokens=100)
    assert "fake-private" not in str(exc.value)


@pytest.fixture
def experiment(tmp_path, monkeypatch):
    clock = SimpleNamespace(now=1900000000.0)
    monkeypatch.setattr(base.time, "time", lambda: clock.now)
    monkeypatch.setattr(base.time, "monotonic", lambda: clock.now)
    root = tmp_path / "run"
    plan, _ = phases.prepare(root, CONFIG.public())
    return root, plan, clock


def diagnostic(experiment, failures=None, content_override=None):
    root, plan, clock = experiment
    calls = []

    class Fake:
        def __init__(self, config, observer):
            self.observer = observer

        def complete(self, messages, **kwargs):
            calls.append(kwargs)
            self.observer({"event": "request_started", "elapsed_ms": 0})
            clock.now += 11
            exc = (failures or {}).get(len(calls))
            if exc:
                if isinstance(exc, ProviderError):
                    phase = "awaiting_headers"
                    if exc.code.startswith("HTTP_"):
                        status = int(exc.code.removeprefix("HTTP_"))
                        self.observer(
                            {
                                "event": "response_headers",
                                "elapsed_ms": 10000,
                                "http_status": status,
                            }
                        )
                        phase = "http_error_status"
                    self.observer(
                        {
                            "event": "failure",
                            "elapsed_ms": 11000,
                            "failed_phase": phase,
                            "error_code": exc.code,
                        }
                    )
                raise exc
            self.observer(
                {"event": "response_headers", "elapsed_ms": 1000, "http_status": 200}
            )
            self.observer(
                {
                    "event": "response_body",
                    "elapsed_ms": 2000,
                    "bytes_read": 100,
                    "body_scope": "complete",
                }
            )
            self.observer({"event": "decoded", "elapsed_ms": 3000})
            task = next(t for t in plan["tasks"].values() if t["messages"] == messages)
            return Completion(
                content_override or json.dumps(task["expected"]),
                "synthetic",
                "fake-response",
                "stop",
                {"prompt_tokens": 100, "completion_tokens": 20},
            )

    return phases.DiagnosticProvider(root, CONFIG, factory=Fake), calls


def execute(experiment, instance, resume=False):
    root, _, _ = experiment
    return phases.execute(root, instance, CONFIG.public(), resume=resume)


def test_full_durable_phases_and_raw_outcome_link(experiment):
    root, _, _ = experiment
    instance, calls = diagnostic(experiment)
    assert execute(experiment, instance)["status"] == "finished"
    report = phases.audit(root, root / "analysis")
    assert len(calls) == len(report["phase_rows"]) == 16
    assert report["base"]["accounting"]["known_usage_requests"] == 16
    assert all(
        r["headers_elapsed_ms"] == r["body_read_ms"] == 1000
        for r in report["phase_rows"]
    )


def test_phase_observation_does_not_retry_service_errors(experiment):
    root, _, _ = experiment
    instance, calls = diagnostic(
        experiment, {i: ProviderError("TIMEOUT") for i in (1, 2, 3)}
    )
    assert execute(experiment, instance)["reason"] == "SERVICE_ERROR_CIRCUIT_OPEN"
    report = phases.audit(root, root / "analysis")
    assert len(calls) == len(report["phase_rows"]) == 3
    assert all(r["failed_phase"] == "awaiting_headers" for r in report["phase_rows"])


def test_committed_trace_and_response_replay_without_new_observation(
    experiment, monkeypatch
):
    root, _, _ = experiment
    instance, calls = diagnostic(experiment)
    original = RequestJournal.save_event
    monkeypatch.setattr(
        RequestJournal,
        "save_event",
        lambda *args: (_ for _ in ()).throw(KeyboardInterrupt()),
    )
    with pytest.raises(KeyboardInterrupt):
        execute(experiment, instance)
    first = phases.audit(root, root / "interrupted")
    assert first["base"]["receipt_only_requests"] == 1
    monkeypatch.setattr(RequestJournal, "save_event", original)
    assert execute(experiment, instance, resume=True)["status"] == "finished"
    report = phases.audit(root, root / "analysis")
    assert len(calls) == len(report["phase_rows"]) == 16


def test_unknown_inflight_preserves_partial_phase_and_never_resends(experiment):
    root, _, _ = experiment
    instance, calls = diagnostic(experiment, {1: KeyboardInterrupt()})
    with pytest.raises(KeyboardInterrupt):
        execute(experiment, instance)
    assert (
        execute(experiment, instance, resume=True)["reason"]
        == "UNKNOWN_INFLIGHT_REQUEST"
    )
    report = phases.audit(root, root / "analysis")
    assert len(calls) == 1 and report["phase_rows"][0]["trace_state"] == "observing"
    assert report["base"]["unknown_inflight"] == 1


@pytest.mark.parametrize("code", ["HTTP_429", "HTTP_401"])
def test_immediate_http_stop_keeps_its_diagnostic_link(experiment, code):
    root, _, _ = experiment
    instance, calls = diagnostic(experiment, {1: ProviderError(code)})
    assert execute(experiment, instance)["status"] == "stopped"
    report = phases.audit(root, root / "analysis")
    assert (
        len(calls) == 1
        and report["phase_rows"][0]["failed_phase"] == "http_error_status"
    )


def test_credential_echo_does_not_enter_either_receipt_table(experiment):
    root, _, _ = experiment
    instance, calls = diagnostic(experiment, content_override=CONFIG.api_key)
    assert execute(experiment, instance)["reason"] == "CREDENTIAL_ECHO"
    report = phases.audit(root, root / "analysis")
    assert (
        len(calls) == 1 and report["base"]["accounting"]["unknown_usage_requests"] == 1
    )
    assert CONFIG.api_key.encode() not in (root / "journal.sqlite3").read_bytes()


def test_gap_between_trace_commit_and_receipt_commit_remains_unknown(
    experiment, monkeypatch
):
    root, _, _ = experiment
    instance, calls = diagnostic(experiment)
    original = instance.persist

    def crash(**kwargs):
        original(**kwargs)
        if kwargs.get("state") == "finished":
            raise KeyboardInterrupt()

    monkeypatch.setattr(instance, "persist", crash)
    with pytest.raises(KeyboardInterrupt):
        execute(experiment, instance)
    assert (
        execute(experiment, instance, resume=True)["reason"]
        == "UNKNOWN_INFLIGHT_REQUEST"
    )
    report = phases.audit(root, root / "analysis")
    assert len(calls) == 1 and report["phase_rows"][0]["trace_state"] == "finished"
    assert report["base"]["accounting"]["recorded_requests"] == 0


def test_phase_plan_tamper_blocks_before_request_intent(experiment):
    root, _, _ = experiment
    instance, calls = diagnostic(experiment)
    (root / "phase-plan.json").write_text("{}")
    with pytest.raises((ValueError, KeyError)):
        execute(experiment, instance)
    assert calls == [] and not (root / "journal.sqlite3").exists()


@pytest.mark.parametrize("tamper", ["chronology", "outcome", "identity"])
def test_phase_audit_rejects_rehashed_tampering(experiment, tamper):
    root, _, _ = experiment
    instance, _ = diagnostic(experiment)
    execute(experiment, instance)
    with sqlite3.connect(root / "journal.sqlite3") as db:
        if tamper == "chronology":
            events = json.loads(
                db.execute(
                    "SELECT events FROM transport WHERE case_id='probe-01'"
                ).fetchone()[0]
            )
            events[2]["elapsed_ms"] = 999
            db.execute(
                "UPDATE transport SET events=?,events_hash=? WHERE case_id='probe-01'",
                (json.dumps(events), fingerprint(events)),
            )
        else:
            column = "outcome_hash" if tamper == "outcome" else "request_hash"
            db.execute(
                f"UPDATE transport SET {column}='changed' WHERE case_id='probe-01'"
            )
    with pytest.raises(ValueError):
        phases.audit(root, root / "analysis")
