import io
import json
from copy import deepcopy
from types import SimpleNamespace

import pytest

from app.verification import bound_adjudication as bound
from app.verification import provider as transport
from app.verification.agent import AgentConfig
from app.verification.baseline import Budget, RunConfig
from app.verification.native_actions import NativeActionProvider
from app.verification.provider import ProviderConfig, ProviderError

CONFIG = ProviderConfig(
    "https://example.invalid/v1/chat/completions", "fake", "private-test"
)


def choice(arguments='{"kind":"review","reason":"unresolved"}', **overrides):
    row = {
        "message": {
            "content": None,
            "tool_calls": [
                {
                    "type": "function",
                    "function": {
                        "name": "submit_contract_action",
                        "arguments": arguments,
                    },
                }
            ],
        },
        "finish_reason": "tool_calls",
    }
    row.update(overrides)
    return row


def opener(monkeypatch, choices):
    requests = []

    def open_request(request, timeout):
        requests.append(json.loads(request.data))
        return io.BytesIO(
            json.dumps(
                {
                    "choices": [choices.pop(0)],
                    "usage": {"prompt_tokens": 5, "completion_tokens": 2},
                }
            ).encode()
        )

    monkeypatch.setattr(
        transport, "build_opener", lambda *_handlers: SimpleNamespace(open=open_request)
    )
    return requests


def test_named_function_is_normalized_and_wire_preserved(monkeypatch):
    original = choice()
    requests = opener(monkeypatch, [deepcopy(original)])
    records = []
    messages = [{"role": "system", "content": bound.system("initial")}]
    client = NativeActionProvider(CONFIG, native_observer=records.append)
    reply = client.complete(messages, timeout=1, max_output_tokens=100)
    assert (
        reply.finish_reason == "stop"
        and reply.content
        == original["message"]["tool_calls"][0]["function"]["arguments"]
    )
    assert (
        records[0]["wire_finish_reason"] == "tool_calls"
        and records[0]["arguments"] == reply.content
    )
    body = requests[0]
    assert body["messages"] == messages and "response_format" not in body
    assert body["tool_choice"]["function"]["name"] == "submit_contract_action"
    assert (
        body["parallel_tool_calls"] is False
        and body["tools"][0]["function"]["strict"] is True
    )
    assert body["tools"][0]["function"]["parameters"] == bound.INITIAL.json_schema()


@pytest.mark.parametrize(
    "mutation",
    [
        "name",
        "multiple",
        "mixed_text",
        "wrong_finish",
        "missing_calls",
        "dict_arguments",
        "not_function",
        "non_dict_call",
    ],
)
def test_unrequested_native_shapes_rejected(monkeypatch, mutation):
    row = choice()
    call = row["message"]["tool_calls"][0]
    if mutation == "name":
        call["function"]["name"] = "read_document"
    elif mutation == "multiple":
        row["message"]["tool_calls"] *= 2
    elif mutation == "mixed_text":
        row["message"]["content"] = "I think"
    elif mutation == "wrong_finish":
        row["finish_reason"] = "stop"
    elif mutation == "missing_calls":
        del row["message"]["tool_calls"]
    elif mutation == "dict_arguments":
        call["function"]["arguments"] = {}
    elif mutation == "not_function":
        call["type"] = "custom"
    elif mutation == "non_dict_call":
        row["message"]["tool_calls"] = [None]
    opener(monkeypatch, [row])
    diagnostics = []
    with pytest.raises(ProviderError, match="NATIVE_ACTION_REJECTED"):
        NativeActionProvider(CONFIG, observer=diagnostics.append).complete(
            [{"role": "system", "content": bound.system("initial")}],
            timeout=1,
            max_output_tokens=100,
        )
    rejected = [d for d in diagnostics if d["event"] == "native_rejected"]
    assert len(rejected) == 1
    assert rejected[0]["reasons"] == [
        {
            "name": "FUNCTION_NAME",
            "multiple": "CALL_COUNT",
            "mixed_text": "MIXED_CONTENT",
            "wrong_finish": "FINISH_REASON",
            "missing_calls": "CALLS_NOT_LIST",
            "dict_arguments": "ARGUMENTS_NOT_STRING",
            "not_function": "CALL_TYPE",
            "non_dict_call": "CALL_NOT_OBJECT",
        }[mutation]
    ]
    assert rejected[0]["reasons"] == transport.native_rejection_reasons(
        rejected[0]["structure"]
    )
    assert "I think" not in json.dumps(rejected)


def test_native_credential_echo_not_saved_to_observer(monkeypatch):
    opener(monkeypatch, [choice('{"kind":"review","reason":"private-test"}')])
    records = []
    diagnostics = []
    with pytest.raises(ProviderError, match="CREDENTIAL_ECHO"):
        NativeActionProvider(
            CONFIG, native_observer=records.append, observer=diagnostics.append
        ).complete(
            [{"role": "system", "content": bound.system("initial")}],
            timeout=1,
            max_output_tokens=100,
        )
    assert records == []
    assert not any(d["event"] == "native_rejected" for d in diagnostics)


def test_rejection_diagnostics_never_include_arbitrary_response_strings(monkeypatch):
    row = choice("sensitive argument", finish_reason="untrusted finish marker")
    row["message"]["content"] = "sensitive commentary"
    row["message"]["tool_calls"][0]["function"]["name"] = "sensitive function name"
    opener(monkeypatch, [row])
    records = []
    with pytest.raises(ProviderError, match="NATIVE_ACTION_REJECTED"):
        NativeActionProvider(CONFIG, observer=records.append).complete(
            [{"role": "system", "content": bound.system("initial")}],
            timeout=1,
            max_output_tokens=100,
        )
    diagnostics = [r for r in records if r["event"] == "native_rejected"]
    assert diagnostics[0]["reasons"] == [
        "FINISH_REASON",
        "MIXED_CONTENT",
        "FUNCTION_NAME",
    ]
    assert "sensitive" not in json.dumps(diagnostics) and "untrusted" not in json.dumps(
        diagnostics
    )


@pytest.mark.parametrize(
    "invalid",
    [
        {
            "kind": "decision",
            "answer": {
                "outcome": "Entailment",
                "citations": [
                    {"span_id": 0, "quote": "Staff may read.", "start": 0, "end": 15}
                ],
                "reason": "source",
            },
        },
        {
            "kind": "decision",
            "answer": {
                "outcome": "Entailment",
                "citations": [{"span_id": 0, "quote": "Staff may read."}],
                "reason": "not read",
            },
        },
        {"kind": "tool", "request": {"operation": "run_shell", "command": "fake"}},
    ],
)
def test_native_format_does_not_bypass_local_action_and_visibility(
    monkeypatch, dataset, invalid
):
    opener(monkeypatch, [choice(json.dumps(invalid))])
    config = RunConfig(max_attempts=1)
    event = bound.execute_initial(
        dataset.inputs[0],
        NativeActionProvider(CONFIG),
        config,
        Budget(config),
        settings=AgentConfig(),
    )
    assert event["decision"]["status"] != "completed"


def test_native_tool_loop_preserves_exact_source_checks(monkeypatch, dataset):
    actions = [
        {"kind": "tool", "request": {"operation": "read_spans", "span_ids": [0]}},
        {
            "kind": "decision",
            "answer": {
                "outcome": "Entailment",
                "citations": [{"span_id": 0, "quote": "Staff may read."}],
                "reason": "source",
            },
        },
    ]
    opener(monkeypatch, [choice(json.dumps(action)) for action in actions])
    config = RunConfig(max_attempts=1)
    event = bound.execute_initial(
        dataset.inputs[0],
        NativeActionProvider(CONFIG),
        config,
        Budget(config),
        settings=AgentConfig(),
    )
    assert event["decision"]["status"] == "completed" and event["decision"][
        "evidence_span_ids"
    ] == [0]
