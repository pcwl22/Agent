"""Strict flat decisions, unchanged source gates and plain JSON wire behavior."""

import json
from copy import deepcopy

import pytest
from test_controller_coverage import long_task

from app.verification import flat_citations as flat
from app.verification.agent import AgentConfig
from app.verification.baseline import Budget, RunConfig
from app.verification.provider import Completion, ProviderConfig, ProviderError
from app.verification.tools import DocumentTools, ToolLimits
from scripts.probe_direct_action_chain import task


def action(source=None):
    source = source or task()
    s = source.spans[0]
    return {
        "status": "completed",
        "label": "Entailment",
        "citations": [
            {
                "span_id": s.span_id,
                "quote": source.text[s.start : s.end],
                "start": s.start,
                "end": s.end,
            }
        ],
        "checked_span_ids": [],
        "reason": "Source permits the action.",
    }


def session(source, *, full=True):
    tools = DocumentTools(source)
    for start in range(0, len(source.text) if full else 1, 8000):
        tools.execute(
            {
                "operation": "read_document",
                "start": start,
                "length": min(8000, len(source.text) - start),
            }
        )
    return tools


@pytest.mark.parametrize("label", ["Entailment", "Contradiction", "NotMentioned", None])
def test_all_flat_variants_and_raw_position_retention(label):
    raw = action()
    raw["label"] = label
    if label in {None, "NotMentioned"}:
        raw["citations"] = []
        raw["checked_span_ids"] = [0, 1] if label else []
        raw["status"] = "completed" if label else "needs_review"
    parsed = flat.INITIAL.validate_python(raw)
    decision, output = flat.finish_initial(parsed, task(), session(task()))
    assert output == raw and decision.label == label
    assert decision.evidence_span_ids == (
        (0,) if label in {"Entailment", "Contradiction"} else ()
    )


@pytest.mark.parametrize(
    "mutation",
    [
        "missing",
        "kind",
        "answer",
        "empty",
        "checked",
        "null_label",
        "blank_reason",
        "bool_id",
        "float_id",
        "extra_citation",
        "half_position",
        "null_position",
        "inverted_position",
        "absence_empty",
        "absence_citations",
        "review_label",
        "review_ids",
    ],
)
def test_schema_rejects_incompatible_variants_and_wrappers(mutation):
    raw = action()
    if mutation == "missing":
        del raw["checked_span_ids"]
    elif mutation == "kind":
        raw["kind"] = "decision"
    elif mutation == "answer":
        raw = {"kind": "decision", "answer": raw}
    elif mutation == "empty":
        raw["citations"] = []
    elif mutation == "checked":
        raw["checked_span_ids"] = [0]
    elif mutation == "null_label":
        raw["label"] = None
    elif mutation == "blank_reason":
        raw["reason"] = " "
    elif mutation == "bool_id":
        raw["citations"][0]["span_id"] = True
    elif mutation == "float_id":
        raw["citations"][0]["span_id"] = 0.0
    elif mutation == "extra_citation":
        raw["citations"][0]["source"] = "unknown"
    elif mutation == "half_position":
        del raw["citations"][0]["end"]
    elif mutation == "null_position":
        raw["citations"][0]["end"] = None
    elif mutation == "inverted_position":
        raw["citations"][0]["start"] = 100
    elif mutation == "absence_empty":
        raw.update(label="NotMentioned", citations=[])
    elif mutation == "absence_citations":
        raw.update(label="NotMentioned", checked_span_ids=[0])
    elif mutation == "review_label":
        raw.update(status="needs_review", citations=[])
    else:
        raw.update(
            status="needs_review", label=None, citations=[], checked_span_ids=[0]
        )
    with pytest.raises(ValueError):
        flat.INITIAL.validate_python(raw)


@pytest.mark.parametrize(
    "mutation",
    [
        "quote",
        "blank_quote",
        "unknown",
        "duplicate",
        "position",
        "absence_unknown",
        "absence_duplicate",
        "partial",
    ],
)
def test_finalizer_rejects_invented_unread_and_mismatching_source(mutation):
    source = long_task()
    raw = action(source)
    if mutation == "quote":
        raw["citations"][0]["quote"] = "invented"
    elif mutation == "blank_quote":
        raw["citations"][0]["quote"] = " "
    elif mutation == "unknown":
        raw["citations"][0]["span_id"] = 9999
    elif mutation == "duplicate":
        raw["citations"] *= 2
    elif mutation == "position":
        raw["citations"][0]["end"] += 1
    elif mutation == "absence_unknown":
        raw.update(label="NotMentioned", citations=[], checked_span_ids=[9999])
    elif mutation == "absence_duplicate":
        raw.update(label="NotMentioned", citations=[], checked_span_ids=[0, 0])
    with pytest.raises(ValueError):
        flat.finish_initial(
            flat.INITIAL.validate_python(raw),
            source,
            session(source, full=mutation != "partial"),
        )


def execute(raw, source=None, settings=None):
    source = source or task()
    config = RunConfig(max_attempts=1, max_calls=1, min_request_interval=0)
    sent = []

    class Fake:
        def complete(self, messages, **kwargs):
            sent.append(deepcopy(messages))
            return Completion(json.dumps(raw), "offline", "offline", "stop", None)

    limits = settings or AgentConfig(max_steps=1, max_model_calls=1)
    event = flat.execute_initial(
        source, Fake(), config, Budget(config), settings=limits
    )
    flat.audit_stages(source, event, limits, config)
    return event, sent, config, limits


def test_full_coverage_before_one_request_including_cross_chunk_source():
    source = long_task()
    raw = action(source)
    s = source.spans[1]
    raw["citations"] = [{"span_id": s.span_id, "quote": source.text[s.start : s.end]}]
    event, sent, _, _ = execute(raw, source)
    assert len(sent) == 1 and len(event["tool_calls"]) == 3
    assert all(t["step"] == 0 for t in event["tool_calls"])
    assert (
        event["decision"]["status"] == "completed" and event["protocol_output"] == raw
    )
    assert event["source_preparation"]["controller_source_view"]["full_source_coverage"]


@pytest.mark.parametrize("mutation", ["view", "tool", "control", "checks"])
def test_source_audit_rejects_tampering(mutation):
    event, _, config, limits = execute(action())
    if mutation == "view":
        event["source_preparation"]["controller_source_view"]["spans"][0]["text"] = (
            "invented"
        )
    elif mutation == "tool":
        event["tool_calls"][0]["step"] = 1
    elif mutation == "control":
        event["control_events"][0]["remaining_case_model_calls"] = 5
    else:
        event["citation_position_checks"][0]["valid"] = False
    with pytest.raises(ValueError):
        flat.audit_stages(task(), event, limits, config)


def test_insufficient_preparation_budget_makes_no_request():
    event, sent, _, _ = execute(
        action(long_task()), long_task(), AgentConfig(tools=ToolLimits(max_calls=1))
    )
    assert (
        not sent
        and event["model_calls"] == 0
        and event["decision"]["status"] != "completed"
    )


def test_plain_json_transport_binds_actual_options_and_forbids_native_fallback():
    _, sent, _, _ = execute(action())
    bindings, actual = [], []

    class Fake:
        def __init__(self, config, **kwargs):
            actual.append(kwargs)

        def complete(self, messages, **kwargs):
            return Completion("{}", None, None, "stop", None)

    p = flat.FlatCitationProvider(
        ProviderConfig(
            "https://example.test/v1/chat/completions", "grok-4.3", "private"
        ),
        wire_observer=bindings.append,
        factory=Fake,
    )
    p.complete(sent[0], timeout=60, max_output_tokens=4096)
    assert actual == [{"observer": None, "response_format": {"type": "json_object"}}]
    assert bindings[0]["body_options"] == flat.OPTIONS
    assert p.public()["transport"]["server_schema_enforcement_assumed"] is False
    assert not p.public()["transport"]["fallback"]
    sent[0][0]["content"] = "wrong system"
    with pytest.raises(ProviderError):
        p.complete(sent[0], timeout=60, max_output_tokens=4096)
    assert len(actual) == 1


def test_nested_invalid_response_is_failed_without_second_call_or_repair():
    event, sent, _, _ = execute({"kind": "decision", "answer": action()})
    assert len(sent) == 1 and event["decision"]["status"] == "failed"
    assert event["protocol_output"] is None and event["parameter_repairs"] == 0
