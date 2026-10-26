"""Fixed low-effort transport; identical JSON-only prompt and local gates."""

import json

from app.verification import single_stream as stream
from app.verification import single_stream_json as version
from app.verification.request_journal import fingerprint
from app.verification.streaming_provider import OPTIONS, StreamingChatProvider

VERSION = "single-original-stream-low/v1"
LOW_OPTIONS = {**OPTIONS, "reasoning_effort": "low"}
INITIAL = version.INITIAL
system = version.system
execute_initial = version.execute_initial
audit_stages = version.audit_stages
audit_transport = stream.audit_transport


def binding(messages, timeout, max_output_tokens):
    result = stream.binding(messages, timeout, max_output_tokens)
    result.update(
        body_options=LOW_OPTIONS,
        body_options_sha256=fingerprint(LOW_OPTIONS),
        wire_size_estimate=len(
            json.dumps(
                {"messages": messages, **LOW_OPTIONS}, ensure_ascii=False
            ).encode()
        )
        + 512
        + max_output_tokens,
    )
    return result


class LowEffortStreamingChatProvider(StreamingChatProvider):
    body_options = LOW_OPTIONS


class FlatCitationProvider(version.FlatCitationProvider):
    protocol_version = VERSION
    body_options = LOW_OPTIONS
    bind = staticmethod(binding)

    def __init__(self, config, *, factory=LowEffortStreamingChatProvider, **kwargs):
        super().__init__(config, factory=factory, **kwargs)
