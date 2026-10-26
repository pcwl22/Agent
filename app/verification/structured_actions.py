"""Opt-in wire schemas for owned bound-agent prompts; no response repair/fallback."""

import hashlib
import json
from copy import deepcopy

from app.verification import bound_adjudication as bound
from app.verification import citation_output_adjudication as citation
from app.verification.provider import ChatProvider, ProviderError
from app.verification.request_journal import fingerprint

VERSION = "structured-bound-actions/v1"


def registry():
    pairs = [(bound.system("initial"), bound.INITIAL, "initial")]
    for mode in ("self", "reviewer"):
        for stage, schema in (
            ("assessment", bound.ASSESSMENT),
            ("adjudication", bound.ADJUDICATION),
        ):
            for protocol in (bound, citation):
                prompt = protocol.role_system(stage, mode)
                pairs.append((prompt, schema, stage))
    return {
        hashlib.sha256(prompt.encode()).hexdigest(): {
            "type": "json_schema",
            "json_schema": {
                "name": f"contract_{stage}",
                "strict": True,
                "schema": schema.json_schema(),
            },
        }
        for prompt, schema, stage in pairs
    }


class StructuredActionProvider:
    def __init__(
        self,
        config,
        *,
        observer=None,
        wire_observer=None,
        factory=ChatProvider,
        context_byte_limit=131072,
    ):
        self.config, self.observer, self.wire_observer = config, observer, wire_observer
        self.factory, self.context_byte_limit = factory, context_byte_limit
        if type(context_byte_limit) is not int or context_byte_limit <= 0:
            raise ValueError("invalid structured context bound")
        self._formats = registry()

    def public(self):
        return {
            **self.config.public(),
            "transport": {
                "version": VERSION,
                "schema_registry": {
                    key: fingerprint(value)
                    for key, value in sorted(self._formats.items())
                },
                "context_byte_limit": self.context_byte_limit,
                "messages_unchanged": True,
                "fallback": False,
            },
        }

    def format_for(self, messages):
        if (
            not messages
            or not isinstance(messages[0], dict)
            or messages[0].get("role") != "system"
            or not isinstance(messages[0].get("content"), str)
        ):
            raise ProviderError("UNKNOWN_ACTION_PROTOCOL")
        key = hashlib.sha256(messages[0]["content"].encode()).hexdigest()
        if key not in self._formats:
            raise ProviderError("UNKNOWN_ACTION_PROTOCOL")
        return deepcopy(self._formats[key])

    def complete(self, messages, *, timeout, max_output_tokens):
        response_format = self.format_for(messages)
        # Additional wire schema is included in this conservative per-call bound.
        # It is not a tokenizer or a replacement for the runner's cumulative budget.
        estimate = (
            len(
                json.dumps(
                    {"messages": messages, "response_format": response_format},
                    ensure_ascii=False,
                ).encode()
            )
            + 512
            + max_output_tokens
        )
        if estimate > self.context_byte_limit:
            raise ProviderError("CONTEXT_PREFLIGHT_EXCEEDED")
        binding = {
            "request_hash": fingerprint(
                {"messages": messages, "max_output_tokens": max_output_tokens}
            ),
            "system_sha256": hashlib.sha256(
                messages[0]["content"].encode()
            ).hexdigest(),
            "response_format_sha256": fingerprint(response_format),
            "response_format": response_format,
            "wire_size_estimate": estimate,
            "timeout": timeout,
            "max_output_tokens": max_output_tokens,
        }
        if self.wire_observer:
            self.wire_observer(binding)
        return self.factory(
            self.config, observer=self.observer, response_format=response_format
        ).complete(messages, timeout=timeout, max_output_tokens=max_output_tokens)
