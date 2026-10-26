"""Full source once, exact span boundaries and independent local provenance."""

import json
from copy import deepcopy

import pytest
from test_controller_coverage import long_task
from test_flat_citations import action

from app.verification import flat_citations as flat
from app.verification import single_source as single
from app.verification.agent import AgentConfig, AgentProtocol
from app.verification.baseline import Budget, RunConfig
from app.verification.provider import Completion
from app.verification.tools import ToolLimits
from scripts.probe_direct_action_chain import task as short_task


def execute(source, raw, *, settings=None, protocol=single):
    sent = []
    config = RunConfig(max_attempts=1, max_calls=1, min_request_interval=0)
    settings = settings or AgentConfig(max_steps=1, max_model_calls=1)

    class Fake:
        def complete(self, messages, **kwargs):
            sent.append(deepcopy(messages))
            return Completion(json.dumps(raw), "offline", "offline", "stop", None)

    event = protocol.execute_initial(
        source, Fake(), config, Budget(config), settings=settings
    )
    protocol.audit_stages(source, event, settings, config)
    return event, sent, settings, config


def test_entire_original_including_unindexed_text_once_and_local_reads_retained():
    source = long_task()
    event, sent, _, _ = execute(source, action(source))
    assert len(sent) == 1 and len(event["tool_calls"]) == 3
    assert all(c["step"] == 0 for c in event["tool_calls"])
    payloads = [json.loads(m["content"]) for m in sent[0][1:]]
    assert not any("tool_result" in p or "citation_view" in p for p in payloads)
    views = [
        p["controller_source_view"] for p in payloads if "controller_source_view" in p
    ]
    assert len(views) == 1 and views[0]["contract_text"] == source.text
    assert views[0]["spans"] == [s.model_dump() for s in source.spans]
    assert all("text" not in s for s in views[0]["spans"])
    assert views[0]["full_source_coverage"] and views[0]["coverage"] == [
        [0, len(source.text)]
    ]
    assert event["protocol_output"] == action(source)
    assert event["decision"]["status"] == "completed"


def test_cross_chunk_citation_and_unicode_character_offsets_are_preserved():
    import hashlib

    from app.verification.models import EvidenceSpan, VerificationInput

    text = "公开原文🙂\n" + "α" * 8001 + "跨块证据🙂"
    source = VerificationInput(
        **{
            **short_task().model_dump(),
            "text": text,
            "document_sha256": hashlib.sha256(text.encode()).hexdigest(),
            "spans": [EvidenceSpan(span_id=7, start=7995, end=8007)],
        }
    )
    event, sent, _, _ = execute(source, action(source))
    assert event["decision"]["status"] == "completed" and len(sent) == 1
    assert event["citation_position_checks"][0]["valid"]
    assert (
        event["source_preparation"]["controller_source_view"]["contract_text"] == text
    )


@pytest.mark.parametrize(
    "mutation",
    [
        "truncate",
        "text",
        "index",
        "coverage",
        "duplicate_view",
        "tool_message",
        "version",
        "step",
        "position_checks",
    ],
)
def test_audit_rejects_source_projection_or_local_provenance_tampering(mutation):
    source = long_task()
    event, _, settings, config = execute(source, action(source))
    if mutation == "truncate":
        event["source_preparation"]["controller_source_view"]["contract_text"] = (
            source.text[:-1]
        )
    elif mutation == "text":
        event["source_preparation"]["controller_source_view"]["contract_text"] = (
            "invented"
        )
    elif mutation == "index":
        event["source_preparation"]["controller_source_view"]["spans"][0]["end"] += 1
    elif mutation == "coverage":
        event["source_preparation"]["controller_source_view"][
            "full_source_coverage"
        ] = False
    elif mutation == "duplicate_view":
        event["transcript"].insert(
            -1, {"role": "user", "content": json.dumps(event["source_preparation"])}
        )
    elif mutation == "tool_message":
        event["transcript"].insert(
            -1,
            {
                "role": "user",
                "content": json.dumps(
                    {"tool_result": event["tool_calls"][0]["result"]}
                ),
            },
        )
    elif mutation == "version":
        event["source_presentation"] = "unknown"
    elif mutation == "step":
        event["tool_calls"][0]["step"] = 1
    else:
        event["citation_position_checks"][0]["valid"] = False
    with pytest.raises(ValueError):
        single.audit_stages(source, event, settings, config)


@pytest.mark.parametrize("failure", ["call_budget", "character_budget"])
def test_partial_reads_do_not_leak_unread_original_or_issue_request(failure):
    settings = AgentConfig(
        tools=ToolLimits(
            max_calls=1 if failure == "call_budget" else 16,
            max_returned_characters=100 if failure == "character_budget" else 40000,
        )
    )
    event, sent, _, _ = execute(long_task(), action(long_task()), settings=settings)
    assert (
        not sent and event["model_calls"] == 0 and event["source_preparation"] is None
    )
    assert all(
        "controller_source_view" not in json.loads(m["content"])
        for m in event["transcript"]
        if m["role"] == "user"
    )


@pytest.mark.parametrize(
    "mutation", ["quote", "position", "unknown", "nested", "absence_duplicate"]
)
def test_single_submission_keeps_strict_quote_position_and_absence_gates(mutation):
    source = long_task()
    raw = action(source)
    if mutation == "quote":
        raw["citations"][0]["quote"] = "invented"
    elif mutation == "position":
        raw["citations"][0]["end"] += 1
    elif mutation == "unknown":
        raw["citations"][0]["span_id"] = 999
    elif mutation == "nested":
        raw = {"answer": raw}
    else:
        raw.update(label="NotMentioned", citations=[], checked_span_ids=[0, 0])
    event, sent, _, _ = execute(source, raw)
    assert len(sent) == 1 and event["decision"]["status"] == "failed"
    assert event["protocol_output"] is None and event["parameter_repairs"] == 0


def test_original_flat_default_history_still_submits_tool_texts():
    event, sent, _, _ = execute(long_task(), action(long_task()), protocol=flat)
    assert len(event["tool_calls"]) == 3 and len(sent) == 1
    assert (
        sum(
            "tool_result" in json.loads(m["content"])
            for m in sent[0]
            if m["role"] == "user"
        )
        == 3
    )
    assert "source_presentation" not in event


def test_history_policy_requires_known_explicit_preparation():
    with pytest.raises(ValueError):
        AgentProtocol(
            "system",
            single.INITIAL,
            "finish",
            single.finish_initial,
            prepare_source_history="unknown",
        )
    with pytest.raises(ValueError):
        AgentProtocol(
            "system",
            single.INITIAL,
            "finish",
            single.finish_initial,
            prepare_source_history="prepared_view_only",
        )
