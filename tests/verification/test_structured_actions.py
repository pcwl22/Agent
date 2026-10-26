import io
import json
from copy import deepcopy
from types import SimpleNamespace
from urllib.error import HTTPError

import pytest

from app.verification import bound_adjudication as bound
from app.verification import citation_output_adjudication as citation
from app.verification import provider as transport
from app.verification.agent import AgentConfig
from app.verification.baseline import Budget, RunConfig
from app.verification.provider import ChatProvider, ProviderConfig, ProviderError
from app.verification.structured_actions import StructuredActionProvider

CONFIG = ProviderConfig(
    "https://example.invalid/v1/chat/completions", "fake", "private-test"
)


@pytest.fixture
def task(dataset):
    return dataset.inputs[0]


def opener(monkeypatch, responses):
    requests = []

    def open_request(request, timeout):
        requests.append(json.loads(request.data))
        value = responses.pop(0)
        if isinstance(value, Exception):
            raise value
        return io.BytesIO(
            json.dumps(
                {
                    "choices": [
                        {"message": {"content": value[0]}, "finish_reason": value[1]}
                    ]
                }
            ).encode()
        )

    monkeypatch.setattr(
        transport, "build_opener", lambda *_handlers: SimpleNamespace(open=open_request)
    )
    return requests


@pytest.mark.parametrize(
    ("stage", "mode", "protocol"),
    [
        ("initial", "reviewer", bound),
        ("assessment", "self", bound),
        ("assessment", "reviewer", citation),
        ("adjudication", "self", citation),
    ],
)
def test_stage_schema_sent_without_changing_messages(
    monkeypatch, stage, mode, protocol
):
    requests = opener(monkeypatch, [("{}", "stop")])
    client = StructuredActionProvider(CONFIG)
    messages = [
        {"role": "system", "content": protocol.role_system(stage, mode)},
        {"role": "user", "content": "public input"},
    ]
    original = deepcopy(messages)
    client.complete(messages, timeout=3, max_output_tokens=100)
    body = requests[0]
    assert messages == original == body["messages"]
    assert body["response_format"]["json_schema"]["name"] == f"contract_{stage}"
    assert body["response_format"]["json_schema"]["strict"] is True
    definition = "Adjudication" if stage == "adjudication" else "SpanQuote"
    assert (
        body["response_format"]["json_schema"]["schema"]["$defs"][definition][
            "additionalProperties"
        ]
        is False
    )


def test_response_format_copy_and_default_are_independent(monkeypatch):
    requests = opener(monkeypatch, [("{}", "stop"), ("{}", "stop")])
    adapter = StructuredActionProvider(CONFIG)
    messages = [{"role": "system", "content": bound.system("initial")}]
    format_ = adapter.format_for(messages)
    custom = ChatProvider(CONFIG, response_format=format_)
    format_["json_schema"]["strict"] = False
    custom.complete(messages, timeout=1, max_output_tokens=100)
    ChatProvider(CONFIG).complete(messages, timeout=1, max_output_tokens=100)
    assert requests[0]["response_format"]["json_schema"]["strict"] is True
    assert requests[1]["response_format"] == {"type": "json_object"}


@pytest.mark.parametrize(
    "messages",
    [
        [],
        [{"role": "user", "content": bound.system("initial")}],
        [
            {"role": "system", "content": "unowned prompt"},
            {"role": "user", "content": bound.system("initial")},
        ],
    ],
)
def test_unowned_or_user_schema_cannot_trigger_transport(monkeypatch, messages):
    requests = opener(monkeypatch, [])
    with pytest.raises(ProviderError, match="UNKNOWN_ACTION_PROTOCOL"):
        StructuredActionProvider(CONFIG).complete(
            messages, timeout=1, max_output_tokens=100
        )
    assert not requests


def test_schema_bytes_count_in_context_preflight(monkeypatch):
    requests = opener(monkeypatch, [])
    messages = [{"role": "system", "content": bound.system("initial")}]
    old_estimate = len(json.dumps(messages, ensure_ascii=False).encode()) + 512 + 100
    with pytest.raises(ProviderError, match="CONTEXT_PREFLIGHT_EXCEEDED"):
        StructuredActionProvider(CONFIG, context_byte_limit=old_estimate + 50).complete(
            messages, timeout=1, max_output_tokens=100
        )
    assert not requests


def test_schema_http_rejection_has_no_json_fallback(monkeypatch):
    requests = opener(
        monkeypatch,
        [
            HTTPError(
                CONFIG.endpoint,
                400,
                "bad schema",
                {},
                io.BytesIO(b"unsupported schema"),
            )
        ],
    )
    with pytest.raises(ProviderError, match="HTTP_400"):
        StructuredActionProvider(CONFIG).complete(
            [{"role": "system", "content": bound.system("initial")}],
            timeout=1,
            max_output_tokens=100,
        )
    assert len(requests) == 1


@pytest.mark.parametrize(
    "format_",
    [
        {"type": "text"},
        {"type": "json_schema"},
        {
            "type": "json_schema",
            "json_schema": {"name": "bad", "schema": {}, "strict": False},
        },
    ],
)
def test_bad_response_format_rejected_before_network(format_):
    with pytest.raises(ValueError, match="invalid response format"):
        ChatProvider(CONFIG, response_format=format_)


@pytest.mark.parametrize(
    ("content", "finish", "reason"),
    [
        ("I will search first.", "stop", "INVALID_AGENT_ACTION"),
        ("", "tool_calls", "OUTPUT_NOT_COMPLETE"),
        (
            '{"kind":"decision","answer":{"outcome":"Entailment","citations":[{"span_id":0,"quote":"x","start":0,"end":1}],"reason":"source"}}',
            "stop",
            "INVALID_AGENT_ACTION",
        ),
    ],
)
def test_provider_ignoring_schema_still_fails_local_validation(
    monkeypatch, task, content, finish, reason
):
    opener(monkeypatch, [(content, finish)])
    config = RunConfig(max_attempts=1)
    event = bound.execute_initial(
        task,
        StructuredActionProvider(CONFIG),
        config,
        Budget(config),
        settings=AgentConfig(),
    )
    assert (
        event["decision"]["status"] == "failed"
        and event["decision"]["reason"] == reason
    )


def test_valid_local_tool_loop_still_checks_source(monkeypatch, task):
    actions = [
        {"kind": "tool", "request": {"operation": "read_spans", "span_ids": [0]}},
        {
            "kind": "decision",
            "answer": {
                "outcome": "Entailment",
                "citations": [
                    {
                        "span_id": 0,
                        "quote": task.text[task.spans[0].start : task.spans[0].end][
                            :100
                        ],
                    }
                ],
                "reason": "observed source",
            },
        },
    ]
    requests = opener(monkeypatch, [(json.dumps(action), "stop") for action in actions])
    config = RunConfig(max_attempts=1)
    event = bound.execute_initial(
        task,
        StructuredActionProvider(CONFIG),
        config,
        Budget(config),
        settings=AgentConfig(),
    )
    assert event["decision"]["status"] == "completed"
    assert event["decision"]["evidence_span_ids"] == [0] and len(requests) == 2
