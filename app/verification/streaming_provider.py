"""Opt-in bounded SSE chat assembly; never persist partial or reasoning text."""

import codecs
import json
import time
from http.client import HTTPException
from urllib.error import HTTPError, URLError
from urllib.request import Request, build_opener

from app.verification.baseline import unique_json
from app.verification.provider import (
    Completion,
    NoRedirect,
    ProviderError,
    retry_after_seconds,
)

VERSION = "bounded-sse-chat/v1"
OPTIONS = {
    "response_format": {"type": "json_object"},
    "stream": True,
    "stream_options": {"include_usage": True},
}
MAX_BYTES = 2 * 1024 * 1024
MAX_FRAME_BYTES = 65536


class EventDecoder:
    """UTF-8, LF/CR/CRLF, comments and multiline data; no EOF-frame repair."""

    def __init__(self):
        self.decoder = codecs.getincrementaldecoder("utf-8")("strict")
        self.line, self.data = [], []
        self.line_bytes = self.frame_bytes = self.total_bytes = 0
        self.after_cr = False
        self.first_character = True

    def feed(self, raw):
        self.total_bytes += len(raw)
        if self.total_bytes > MAX_BYTES:
            raise ProviderError("RESPONSE_TOO_LARGE")
        events = []
        for ch in self.decoder.decode(raw):
            if self.first_character:
                self.first_character = False
                if ch == "\ufeff":
                    continue
            if self.after_cr and ch == "\n":
                self.after_cr = False
                continue
            self.after_cr = ch == "\r"
            if ch in "\r\n":
                line = "".join(self.line)
                self.line = []
                self.line_bytes = 0
                if not line:
                    if self.data:
                        events.append("\n".join(self.data))
                    self.data = []
                    self.frame_bytes = 0
                elif line.startswith("data:"):
                    value = line[5:]
                    self.data.append(value.removeprefix(" "))
                elif line == "data":
                    self.data.append("")
            else:
                count = len(ch.encode("utf-8"))
                self.line_bytes += count
                self.frame_bytes += count
                if max(self.line_bytes, self.frame_bytes) > MAX_FRAME_BYTES:
                    raise ProviderError("STREAM_FRAME_TOO_LARGE")
                self.line.append(ch)
        return events


class ChatAssembly:
    """One choice, immutable metadata, explicit finish and DONE; raw content only."""

    def __init__(self, private_value, emit):
        self.private_value, self.emit = private_value, emit
        self.content = ""
        self.model = self.response_id = self.finish_reason = self.usage = None
        self.done = False
        self.chunks = self.content_deltas = 0
        self.reasoning_seen = False

    def accept(self, data):
        if self.done:
            raise ProviderError("INVALID_PROVIDER_RESPONSE")
        if data == "[DONE]":
            if self.finish_reason is None:
                raise ProviderError("STREAM_INCOMPLETE")
            self.done = True
            return
        value = json.loads(data, object_pairs_hook=unique_json)
        if not isinstance(value, dict) or "error" in value:
            raise ProviderError("INVALID_PROVIDER_RESPONSE")
        if self.private_value in json.dumps(value, ensure_ascii=False):
            raise ProviderError("CREDENTIAL_ECHO")
        for field, attr in (("model", "model"), ("id", "response_id")):
            current = value.get(field)
            if current is not None:
                if not isinstance(current, str):
                    raise ProviderError("INVALID_PROVIDER_RESPONSE")
                previous = getattr(self, attr)
                if previous is not None and previous != current:
                    raise ProviderError("STREAM_METADATA_CHANGED")
                setattr(self, attr, current)
        choices = value.get("choices")
        if not isinstance(choices, list):
            raise ProviderError("INVALID_PROVIDER_RESPONSE")
        usage = value.get("usage")
        if usage is not None:
            if not isinstance(usage, dict):
                raise ProviderError("INVALID_PROVIDER_RESPONSE")
            if self.usage is not None and self.usage != usage:
                raise ProviderError("STREAM_USAGE_CHANGED")
            self.usage = usage
        if not choices:
            if usage is None or self.finish_reason is None:
                raise ProviderError("INVALID_PROVIDER_RESPONSE")
            return
        if len(choices) != 1 or not isinstance(choices[0], dict):
            raise ProviderError("INVALID_PROVIDER_RESPONSE")
        choice = choices[0]
        if type(choice.get("index")) is not int or choice["index"] != 0:
            raise ProviderError("INVALID_PROVIDER_RESPONSE")
        delta = choice.get("delta")
        if not isinstance(delta, dict) or self.finish_reason is not None:
            raise ProviderError("INVALID_PROVIDER_RESPONSE")
        if delta.get("tool_calls") or delta.get("function_call"):
            raise ProviderError("STREAM_TOOL_CALL_REJECTED")
        if delta.get("refusal"):
            raise ProviderError("STREAM_REFUSAL")
        self.chunks += 1
        if self.chunks == 1:
            self.emit("stream_first_delta")
        if delta.get("reasoning_content") or delta.get("reasoning"):
            if not self.reasoning_seen:
                self.emit("stream_first_reasoning_signal")
            self.reasoning_seen = True
        piece = delta.get("content")
        if piece is not None:
            if not isinstance(piece, str):
                raise ProviderError("INVALID_PROVIDER_RESPONSE")
            if piece:
                self.content += piece
                if self.private_value in self.content:
                    raise ProviderError("CREDENTIAL_ECHO")
                self.content_deltas += 1
                if self.content_deltas == 1:
                    self.emit("stream_first_content")
        finish = choice.get("finish_reason")
        if finish is not None:
            if finish not in {"stop", "length", "content_filter"}:
                raise ProviderError("INVALID_PROVIDER_RESPONSE")
            self.finish_reason = finish

    def completion(self):
        if not self.done or self.finish_reason is None:
            raise ProviderError("STREAM_INCOMPLETE")
        return Completion(
            self.content, self.model, self.response_id, self.finish_reason, self.usage
        )


def remaining_socket(response, remaining):
    # CPython 3.12 urllib/http.client path verified from this pinned runtime.
    # No silent unbounded read when an incompatible response wrapper is supplied.
    try:
        sock = response.fp.raw._sock
    except AttributeError:
        raise ProviderError("STREAM_DEADLINE_SOCKET_UNAVAILABLE") from None
    sock.settimeout(remaining)


class StreamingChatProvider:
    body_options = OPTIONS

    def __init__(self, config, *, observer=None, response_format=None):
        if response_format not in (None, {"type": "json_object"}):
            raise ValueError("streaming supports JSON object only")
        self.config, self.observer = config, observer

    def complete(self, messages, *, timeout, max_output_tokens):
        started = time.monotonic()
        deadline = started + timeout
        phase = "awaiting_headers"

        def emit(event, **values):
            if self.observer:
                try:
                    self.observer(
                        {
                            "event": event,
                            "elapsed_ms": round((time.monotonic() - started) * 1000, 3),
                            **values,
                        }
                    )
                except Exception:  # noqa: BLE001 - observer messages can contain secrets
                    raise RuntimeError("TRANSPORT_OBSERVER_FAILED") from None

        def remaining():
            value = deadline - time.monotonic()
            if value <= 0:
                raise ProviderError("TIMEOUT", retryable=True)
            return value

        request = Request(
            self.config.endpoint,
            method="POST",
            headers={
                "Authorization": f"Bearer {self.config.api_key}",
                "Content-Type": "application/json",
                "Accept": "text/event-stream",
                "User-Agent": "ContractEvidence-StreamingDiagnostic/1.0",
            },
            data=json.dumps(
                {
                    "model": self.config.model,
                    "messages": messages,
                    "temperature": 0,
                    "max_tokens": max_output_tokens,
                    **self.body_options,
                },
                ensure_ascii=False,
            ).encode("utf-8"),
        )
        assembly = ChatAssembly(self.config.api_key, emit)
        decoder = EventDecoder()
        first_bytes = False
        try:
            emit("request_started")
            with build_opener(NoRedirect()).open(
                request, timeout=remaining()
            ) as response:
                emit("response_headers", http_status=getattr(response, "status", 200))
                remaining()
                mime = (
                    response.headers.get("Content-Type", "")
                    .split(";", 1)[0]
                    .strip()
                    .lower()
                )
                if mime != "text/event-stream":
                    raise ProviderError("STREAMING_UNSUPPORTED_MIME")
                phase = "reading_event_stream"
                while not assembly.done:
                    remaining_socket(response, remaining())
                    raw = response.read1(8192)
                    remaining()
                    if not raw:
                        raise ProviderError("STREAM_INCOMPLETE")
                    if not first_bytes:
                        emit("stream_first_bytes")
                        first_bytes = True
                    for event in decoder.feed(raw):
                        assembly.accept(event)
                remaining()
                reply = assembly.completion()
                emit(
                    "stream_complete",
                    bytes_read=decoder.total_bytes,
                    delta_chunks=assembly.chunks,
                    content_deltas=assembly.content_deltas,
                    usage_present=reply.usage is not None,
                )
                emit("decoded")
                return reply
        except HTTPError as exc:
            emit("response_headers", http_status=exc.code)
            retry = (
                retry_after_seconds(exc.headers.get("Retry-After"))
                if exc.code == 429 and exc.headers
                else None
            )
            exc.close()
            code = f"HTTP_{exc.code}"
            emit("failure", failed_phase="http_error_status", error_code=code)
            raise ProviderError(
                code,
                retryable=exc.code in {408, 429, 500, 502, 503, 504},
                retry_after=retry,
            ) from None
        except ProviderError as exc:
            emit("failure", failed_phase=phase, error_code=exc.code)
            raise
        except (TimeoutError, URLError, OSError, HTTPException) as exc:
            timed = isinstance(exc, TimeoutError) or isinstance(
                getattr(exc, "reason", None), TimeoutError
            )
            code = "TIMEOUT" if timed else "CONNECTION_ERROR"
            emit("failure", failed_phase=phase, error_code=code)
            raise ProviderError(code, retryable=True) from None
        except (ValueError, TypeError, KeyError, UnicodeError):
            emit("failure", failed_phase=phase, error_code="INVALID_PROVIDER_RESPONSE")
            raise ProviderError("INVALID_PROVIDER_RESPONSE") from None
