"""SSE framing, closed telemetry, timeout/size bounds and no partial answers."""

import io
import json
from http.client import IncompleteRead
from itertools import pairwise
from types import SimpleNamespace
from urllib.error import HTTPError

import pytest

from app.verification import streaming_provider as stream
from app.verification.provider import NoRedirect, ProviderConfig, ProviderError

PROFILE = ProviderConfig(
    "https://site2.example/v1/chat/completions", "glm-5.3", "private-stream-key", 2
)


def chunk(content=None, finish=None, **delta):
    return {
        "id": "stream-id",
        "model": "glm-5.3",
        "choices": [
            {
                "index": 0,
                "delta": {
                    **delta,
                    **({"content": content} if content is not None else {}),
                },
                "finish_reason": finish,
            }
        ],
    }


def event(value, ending="\n\n"):
    return (
        "data: "
        + (value if isinstance(value, str) else json.dumps(value, ensure_ascii=False))
        + ending
    ).encode()


def successful(content="{}", *, usage=True):
    frames = [
        event(chunk(role="assistant")),
        event(chunk(content)),
        event(chunk(finish="stop")),
    ]
    if usage:
        frames.append(
            event(
                {"choices": [], "usage": {"prompt_tokens": 10, "completion_tokens": 5}}
            )
        )
    frames.append(event("[DONE]"))
    return frames


def client(monkeypatch, frames, *, mime="text/event-stream; charset=utf-8", clock=None):
    sent, trace, timeouts = [], [], []

    class Response:
        status = 200
        fp = SimpleNamespace(
            raw=SimpleNamespace(_sock=SimpleNamespace(settimeout=timeouts.append))
        )

        def __init__(self):
            self.headers = {"Content-Type": mime}
            self.frames = iter(frames)

        def __enter__(self):
            return self

        def __exit__(self, *a):
            pass

        def read1(self, n):
            result = next(self.frames, b"")
            if isinstance(result, BaseException):
                raise result
            return result

    class Opener:
        def open(self, request, timeout):
            sent.append(request)
            return Response()

    def opener(*handlers):
        assert len(handlers) == 1 and isinstance(handlers[0], NoRedirect)
        return Opener()

    monkeypatch.setattr(stream, "build_opener", opener)
    if clock is not None:
        monkeypatch.setattr(stream.time, "monotonic", clock)
    return (
        stream.StreamingChatProvider(PROFILE, observer=trace.append),
        sent,
        trace,
        timeouts,
    )


def test_actual_body_streams_and_assembles_exact_content_without_reasoning(monkeypatch):
    frames = [
        event(chunk(reasoning_content="private reasoning must not be logged")),
        *successful('{"中文":"🙂"}'),
    ]
    instance, sent, trace, _ = client(monkeypatch, frames)
    result = instance.complete(
        [{"role": "user", "content": "public"}], timeout=60, max_output_tokens=4096
    )
    assert result.content == '{"中文":"🙂"}' and result.finish_reason == "stop"
    assert result.usage == {"prompt_tokens": 10, "completion_tokens": 5}
    body = json.loads(sent[0].data)
    assert body["stream"] is True and body["stream_options"] == {"include_usage": True}
    assert body["response_format"] == {"type": "json_object"} and "tools" not in body
    assert sent[0].get_header("Accept") == "text/event-stream"
    assert "private reasoning" not in json.dumps(
        trace
    ) and PROFILE.api_key not in json.dumps(trace)
    names = [e["event"] for e in trace]
    assert (
        names.index("stream_first_reasoning_signal")
        < names.index("stream_first_content")
        < names.index("stream_complete")
    )


@pytest.mark.parametrize("ending", ["\n\n", "\r\r", "\r\n\r\n"])
def test_fragmented_utf8_bom_crlf_comments_and_multiline_data(ending):
    decoder = stream.EventDecoder()
    wire = (
        "\ufeff: heartbeat" + ending + 'data: {"中":\n' + 'data: "🙂"}' + ending
    ).encode()
    events = []
    for byte in wire:
        events.extend(decoder.feed(bytes([byte])))
    assert len(events) == 1 and json.loads(events[0]) == {"中": "🙂"}


def test_eof_does_not_complete_unterminated_sse_event():
    decoder = stream.EventDecoder()
    assert decoder.feed(b"data: [DONE]\n") == []


@pytest.mark.parametrize(
    "frames,code",
    [
        ([event(chunk("{"))], "STREAM_INCOMPLETE"),
        ([event(chunk("{}", finish="stop"))], "STREAM_INCOMPLETE"),
        ([event("[DONE]")], "STREAM_INCOMPLETE"),
        ([event(chunk(tool_calls=[{"unknown": "call"}]))], "STREAM_TOOL_CALL_REJECTED"),
        (
            [event({"error": {"message": "private-stream-key"}})],
            "INVALID_PROVIDER_RESPONSE",
        ),
        (
            [event({"choices": [{"index": 1, "delta": {"content": "{}"}}]})],
            "INVALID_PROVIDER_RESPONSE",
        ),
        ([event(chunk("{}", refusal="refused"))], "STREAM_REFUSAL"),
    ],
)
def test_partial_malformed_or_native_stream_never_returns_completion(
    monkeypatch, frames, code
):
    instance, _, trace, _ = client(monkeypatch, frames)
    with pytest.raises(ProviderError) as exc:
        instance.complete([], timeout=60, max_output_tokens=4096)
    assert exc.value.code == code and trace[-1]["error_code"] == code
    assert not any(e["event"] == "decoded" for e in trace)
    assert PROFILE.api_key not in json.dumps(trace)


def test_split_content_credential_echo_is_not_persisted(monkeypatch):
    instance, _, trace, _ = client(
        monkeypatch,
        [event(chunk(PROFILE.api_key[:9])), event(chunk(PROFILE.api_key[9:]))],
    )
    with pytest.raises(ProviderError, match="CREDENTIAL_ECHO"):
        instance.complete([], timeout=60, max_output_tokens=4096)
    assert PROFILE.api_key not in json.dumps(trace) and all(
        "content" not in e for e in trace
    )


def test_non_sse_response_is_rejected_without_json_fallback(monkeypatch):
    instance, sent, trace, _ = client(
        monkeypatch, successful(), mime="application/json"
    )
    with pytest.raises(ProviderError, match="STREAMING_UNSUPPORTED_MIME"):
        instance.complete([], timeout=60, max_output_tokens=4096)
    assert len(sent) == 1 and not any(e["event"] == "stream_first_bytes" for e in trace)


def test_empty_usage_stays_unknown_and_length_finish_is_not_normalized(monkeypatch):
    instance, _, _, _ = client(
        monkeypatch, [event(chunk("{}", finish="length")), event("[DONE]")]
    )
    result = instance.complete([], timeout=60, max_output_tokens=4096)
    assert result.usage is None and result.finish_reason == "length"


def test_heartbeat_drip_cannot_reset_total_monotonic_budget(monkeypatch):
    count = [0]

    def clock():
        count[0] += 1
        return 0 if count[0] <= 10 else 61

    instance, _, trace, _ = client(monkeypatch, [b": keepalive\n\n"] * 100, clock=clock)
    with pytest.raises(ProviderError, match="TIMEOUT"):
        instance.complete([], timeout=60, max_output_tokens=4096)
    assert trace[-1]["failed_phase"] == "reading_event_stream" and not any(
        e["event"] == "stream_first_content" for e in trace
    )


def test_each_read_uses_remaining_socket_timeout(monkeypatch):
    now = [0]

    def clock():
        now[0] += 0.01
        return now[0]

    instance, _, _, timeouts = client(monkeypatch, successful(), clock=clock)
    instance.complete([], timeout=60, max_output_tokens=4096)
    assert len(timeouts) > 1 and all(0 < b < a <= 60 for a, b in pairwise(timeouts))


def test_broken_http_chunk_is_sanitized_without_partial_text(monkeypatch):
    instance, _, trace, _ = client(monkeypatch, [IncompleteRead(b"partial-secret")])
    with pytest.raises(ProviderError, match="CONNECTION_ERROR"):
        instance.complete([], timeout=60, max_output_tokens=4096)
    assert trace[-1]["error_code"] == "CONNECTION_ERROR"
    assert "partial-secret" not in json.dumps(trace)


def test_frame_and_total_bytes_have_finite_bounds():
    with pytest.raises(ProviderError, match="STREAM_FRAME_TOO_LARGE"):
        stream.EventDecoder().feed(b"data: " + b"x" * 65537)
    with pytest.raises(ProviderError, match="RESPONSE_TOO_LARGE"):
        stream.EventDecoder().feed(b"x" * (stream.MAX_BYTES + 1))


def test_http_error_body_is_not_read_or_exposed(monkeypatch):
    trace = []

    class Opener:
        def open(self, *a, **kw):
            raise HTTPError(
                PROFILE.endpoint,
                429,
                "private",
                {"Retry-After": "10"},
                io.BytesIO(b"private-stream-key"),
            )

    monkeypatch.setattr(stream, "build_opener", lambda *a: Opener())
    instance = stream.StreamingChatProvider(PROFILE, observer=trace.append)
    with pytest.raises(ProviderError) as exc:
        instance.complete([], timeout=60, max_output_tokens=4096)
    assert exc.value.code == "HTTP_429" and exc.value.retry_after == 10
    assert PROFILE.api_key not in json.dumps(trace)


def test_incompatible_socket_wrapper_fails_closed():
    with pytest.raises(ProviderError, match="STREAM_DEADLINE_SOCKET_UNAVAILABLE"):
        stream.remaining_socket(io.BytesIO(), 1)
