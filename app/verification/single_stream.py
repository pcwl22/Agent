"""Same single original / local schema, opt-in streaming transport only."""

import json
import math

from app.verification import flat_citations as flat
from app.verification import single_source as single
from app.verification.provider import ProviderError
from app.verification.request_journal import fingerprint
from app.verification.streaming_provider import (
    MAX_BYTES,
    MAX_FRAME_BYTES,
    OPTIONS,
    StreamingChatProvider,
)

VERSION = "single-original-stream-diagnostic/v1"
INITIAL = single.INITIAL
system = single.system
execute_initial = single.execute_initial
audit_stages = single.audit_stages


def binding(messages, timeout, max_output_tokens):
    result = flat.binding(messages, timeout, max_output_tokens)
    result.update(
        body_options=OPTIONS,
        body_options_sha256=fingerprint(OPTIONS),
        wire_size_estimate=len(
            json.dumps({"messages": messages, **OPTIONS}, ensure_ascii=False).encode()
        )
        + 512
        + max_output_tokens,
    )
    return result


class FlatCitationProvider(single.FlatCitationProvider):
    protocol_version = VERSION
    body_options = OPTIONS
    bind = staticmethod(binding)

    def __init__(self, config, *, factory=StreamingChatProvider, **kwargs):
        super().__init__(config, factory=factory, **kwargs)

    def public(self):
        result = super().public()
        result["transport"].update(
            mode="json_object_stream_local_schema",
            body_options=self.body_options,
            stream_bounds={
                "max_bytes": MAX_BYTES,
                "max_frame_bytes": MAX_FRAME_BYTES,
                "deadline": "monotonic request timeout checked before/after reads; socket read timeout uses remaining budget; DNS/one lower-level operation may overrun",
            },
            partial_output_retained=False,
            reasoning_text_retained=False,
        )
        return result

    def complete(self, messages, *, timeout, max_output_tokens):
        if not messages or messages[0] != {"role": "system", "content": self.prompt()}:
            raise ProviderError("UNKNOWN_ACTION_PROTOCOL")
        try:
            control = json.loads(
                messages[-1]["content"], object_pairs_hook=flat.unique_json
            )["controller"]
            if messages[-1]["role"] != "user" or control["action_stage"] != "decision":
                raise ValueError("wrong stage")
        except (ValueError, KeyError, TypeError):
            raise ProviderError("UNKNOWN_ACTION_STAGE") from None
        record = self.bind(messages, timeout, max_output_tokens)
        if record["wire_size_estimate"] > self.context_byte_limit:
            raise ProviderError("CONTEXT_PREFLIGHT_EXCEEDED")
        if self.wire_observer:
            self.wire_observer(record)
        return self.factory(
            self.config, observer=self.observer, response_format={"type": "json_object"}
        ).complete(messages, timeout=timeout, max_output_tokens=max_output_tokens)


def audit_transport(phases, receipt):
    """Closed telemetry vocabulary; first bytes/delta are not completed answers."""
    allowed = {
        "request_started",
        "response_headers",
        "stream_first_bytes",
        "stream_first_delta",
        "stream_first_reasoning_signal",
        "stream_first_content",
        "stream_complete",
        "decoded",
        "failure",
    }
    counts = {name: sum(e["event"] == name for e in phases) for name in allowed}
    if (
        not phases
        or phases[0]["event"] != "request_started"
        or any(e["event"] not in allowed for e in phases)
    ):
        raise ValueError("unknown stream trace")
    if any(n > 1 for n in counts.values()):
        raise ValueError("duplicate stream phase")
    previous = -1
    for event in phases:
        name = event["event"]
        extra = (
            {"http_status"}
            if name == "response_headers"
            else {"bytes_read", "delta_chunks", "content_deltas", "usage_present"}
            if name == "stream_complete"
            else {"failed_phase", "error_code"}
            if name == "failure"
            else set()
        )
        if set(event) != {"event", "elapsed_ms", *extra}:
            raise ValueError("unexpected stream trace fields")
        elapsed = event["elapsed_ms"]
        if (
            type(elapsed) not in (int, float)
            or not math.isfinite(elapsed)
            or not previous <= elapsed
        ):
            raise ValueError("stream time order differs")
        previous = elapsed
    names = [e["event"] for e in phases]
    for before, after in (
        ("request_started", "response_headers"),
        ("response_headers", "stream_first_bytes"),
        ("stream_first_bytes", "stream_first_delta"),
        ("stream_first_delta", "stream_first_content"),
        ("stream_first_delta", "stream_first_reasoning_signal"),
        ("stream_first_delta", "stream_complete"),
        ("stream_complete", "decoded"),
    ):
        if after in names and (
            before not in names or names.index(after) < names.index(before)
        ):
            raise ValueError("stream phase order differs")
    if receipt["kind"] == "completion":
        if (
            phases[-1]["event"] != "decoded"
            or counts["stream_complete"] != 1
            or counts["failure"]
        ):
            raise ValueError("stream completion trace differs")
        complete = next(e for e in phases if e["event"] == "stream_complete")
        if any(
            type(complete[k]) is not int
            for k in ("bytes_read", "delta_chunks", "content_deltas")
        ) or not (
            0 < complete["bytes_read"] <= MAX_BYTES
            and 0 <= complete["content_deltas"] <= complete["delta_chunks"]
            and complete["delta_chunks"] >= 1
            and type(complete["usage_present"]) is bool
            and complete["usage_present"]
            == (receipt["completion"]["usage"] is not None)
            and bool(complete["content_deltas"]) == bool(counts["stream_first_content"])
        ):
            raise ValueError("stream completion counters differ")
    elif receipt["code"] == "CREDENTIAL_ECHO" and phases[-1]["event"] == "decoded":
        pass
    elif (
        phases[-1]["event"] != "failure"
        or phases[-1]["error_code"] != receipt["code"]
        or counts["decoded"]
    ):
        raise ValueError("stream error trace differs")
    return {
        name: next((e["elapsed_ms"] for e in phases if e["event"] == name), None)
        for name in (
            "response_headers",
            "stream_first_bytes",
            "stream_first_delta",
            "stream_first_reasoning_signal",
            "stream_first_content",
            "stream_complete",
        )
    }
