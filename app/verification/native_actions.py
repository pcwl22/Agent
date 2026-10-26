"""Opt-in single named native function mapped to the existing local JSON protocol."""

import hashlib
import json

from app.verification.provider import (
    NATIVE_DIAGNOSTICS_VERSION,
    ProviderError,
    native_action_options,
)
from app.verification.request_journal import fingerprint
from app.verification.structured_actions import StructuredActionProvider

VERSION = "native-bound-actions/v1"


class NativeActionProvider(StructuredActionProvider):
    def __init__(self, config, *, native_observer=None, **kwargs):
        super().__init__(config, **kwargs)
        self.native_observer = native_observer

    def public(self):
        result = super().public()
        result["transport"].update(
            version=VERSION,
            mode="forced_single_function",
            function_name="submit_contract_action",
            native_rejection_diagnostics=NATIVE_DIAGNOSTICS_VERSION,
            finish_mapping="tool_calls -> stop only for one exact named call with empty text",
            schema_registry={
                key: fingerprint(native_action_options(value["json_schema"]["schema"]))
                for key, value in sorted(self._formats.items())
            },
        )
        return result

    def complete(self, messages, *, timeout, max_output_tokens):
        schema = self.format_for(messages)["json_schema"]["schema"]
        options = native_action_options(schema)
        estimate = (
            len(
                json.dumps(
                    {"messages": messages, **options}, ensure_ascii=False
                ).encode()
            )
            + 512
            + max_output_tokens
        )
        if estimate > self.context_byte_limit:
            raise ProviderError("CONTEXT_PREFLIGHT_EXCEEDED")
        if self.wire_observer:
            self.wire_observer(
                {
                    "request_hash": fingerprint(
                        {"messages": messages, "max_output_tokens": max_output_tokens}
                    ),
                    "system_sha256": hashlib.sha256(
                        messages[0]["content"].encode()
                    ).hexdigest(),
                    "body_options": options,
                    "body_options_sha256": fingerprint(options),
                    "wire_size_estimate": estimate,
                    "timeout": timeout,
                    "max_output_tokens": max_output_tokens,
                }
            )
        return self.factory(
            self.config,
            observer=self.observer,
            action_schema=schema,
            native_observer=self.native_observer,
        ).complete(messages, timeout=timeout, max_output_tokens=max_output_tokens)
