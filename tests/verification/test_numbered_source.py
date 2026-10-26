"""Lossless numbered source, overlaps/gaps/Unicode and original citation gates."""

import hashlib
import json
from copy import deepcopy

import pytest
from test_controller_coverage import long_task
from test_flat_citations import action
from test_single_source import execute

from app.verification import numbered_source as numbered
from app.verification.agent import AgentConfig
from app.verification.models import EvidenceSpan, VerificationInput
from app.verification.tools import DocumentTools, ToolLimits
from scripts.probe_direct_action_chain import task as short_task


def source(text, spans):
    return VerificationInput(
        **{
            **short_task().model_dump(),
            "text": text,
            "document_sha256": hashlib.sha256(text.encode()).hexdigest(),
            "spans": spans,
        }
    )


@pytest.mark.parametrize(
    "spans",
    [
        [],
        [EvidenceSpan(span_id=8, start=1, end=5)],
        [
            EvidenceSpan(span_id=8, start=1, end=6),
            EvidenceSpan(span_id=3, start=3, end=8),
        ],
        [
            EvidenceSpan(span_id=8, start=1, end=6),
            EvidenceSpan(span_id=3, start=1, end=6),
        ],
        [
            EvidenceSpan(span_id=8, start=0, end=3),
            EvidenceSpan(span_id=3, start=3, end=9),
        ],
    ],
)
def test_partition_is_lossless_and_every_original_span_reconstructs(spans):
    task = source(" A🙂\r\n中文 Ω", spans)
    parts = numbered.segments(task)
    assert "".join(p["text"] for p in parts) == task.text
    assert parts[0]["start"] == 0 and parts[-1]["end"] == len(task.text)
    assert sum(len(p["text"]) for p in parts) == len(task.text)
    for index, part in enumerate(parts):
        assert (
            part["start"] < part["end"]
            and part["text"] == task.text[part["start"] : part["end"]]
        )
        if index:
            assert parts[index - 1]["end"] == part["start"]
        assert set(part["span_ids"]) <= {s.span_id for s in spans}
    for span in spans:
        carrying = [p for p in parts if span.span_id in p["span_ids"]]
        assert "".join(p["text"] for p in carrying) == task.text[span.start : span.end]
        assert carrying[0]["start"] == span.start and carrying[-1]["end"] == span.end


def test_source_crosses_read_chunks_without_duplicate_text_or_tool_messages():
    task = long_task()
    raw = action(task)
    span = task.spans[1]
    raw["citations"] = [
        {
            "span_id": span.span_id,
            "quote": task.text[span.start : span.end],
            "start": span.start,
            "end": span.end,
        }
    ]
    event, sent, _, _ = execute(task, raw, protocol=numbered)
    assert (
        event["decision"]["status"] == "completed"
        and len(event["tool_calls"]) == 3
        and len(sent) == 1
    )
    view = event["source_preparation"]["controller_source_view"]
    assert "".join(p["text"] for p in view["segments"]) == task.text
    assert "contract_text" not in view and all("text" not in s for s in view["spans"])
    payloads = [json.loads(m["content"]) for m in sent[0][1:]]
    assert sum("controller_source_view" in p for p in payloads) == 1
    assert not any("tool_result" in p or "citation_view" in p for p in payloads)
    assert event["citation_position_checks"][0]["valid"]


def test_quote_crossing_overlapping_segments_uses_original_full_span_positions():
    task = source(
        "gap abcdefgh tail",
        [
            EvidenceSpan(span_id=8, start=4, end=12),
            EvidenceSpan(span_id=3, start=6, end=10),
        ],
    )
    raw = action(task)
    event, _, _, _ = execute(task, raw, protocol=numbered)
    assert event["decision"]["status"] == "completed"
    assert [
        p["span_ids"]
        for p in event["source_preparation"]["controller_source_view"]["segments"]
    ] == [[], [8], [3, 8], [8], []]
    # Positions belong to original span8, not the first segment bearing span8.
    raw["citations"][0]["end"] = 6
    event, _, _, _ = execute(task, raw, protocol=numbered)
    assert event["decision"]["reason"] == "INVALID_FINAL_DECISION"


@pytest.mark.parametrize(
    "mutation",
    [
        "text",
        "drop_gap",
        "duplicate",
        "id",
        "position",
        "span_index",
        "coverage",
        "version",
        "extra_tool",
        "duplicate_view",
    ],
)
def test_independent_audit_rejects_projection_tamper_even_when_transcript_matches(
    mutation,
):
    task = long_task()
    event, _, settings, config = execute(task, action(task), protocol=numbered)
    view = event["source_preparation"]["controller_source_view"]
    if mutation == "text":
        view["segments"][0]["text"] = "invented"
    elif mutation == "drop_gap":
        view["segments"] = [p for p in view["segments"] if p["span_ids"]]
    elif mutation == "duplicate":
        view["segments"].append(deepcopy(view["segments"][-1]))
    elif mutation == "id":
        view["segments"][0]["span_ids"] = [999]
    elif mutation == "position":
        view["segments"][0]["end"] += 1
    elif mutation == "span_index":
        view["spans"][0]["end"] += 1
    elif mutation == "coverage":
        view["full_source_coverage"] = False
    elif mutation == "version":
        event["source_presentation"] = "other"
    elif mutation == "extra_tool":
        event["transcript"].insert(
            -1,
            {
                "role": "user",
                "content": json.dumps(
                    {"tool_result": event["tool_calls"][0]["result"]}
                ),
            },
        )
    else:
        event["transcript"].insert(
            -1, {"role": "user", "content": json.dumps(event["source_preparation"])}
        )
    for message in event["transcript"]:
        if message["role"] == "user" and "controller_source_view" in json.loads(
            message["content"]
        ):
            message["content"] = json.dumps(
                event["source_preparation"], ensure_ascii=False
            )
    with pytest.raises(ValueError):
        numbered.audit_stages(task, event, settings, config)


@pytest.mark.parametrize("failure", ["call_budget", "character_budget"])
def test_partial_reads_never_supply_numbered_original_or_send_request(failure):
    settings = AgentConfig(
        tools=ToolLimits(
            max_calls=1 if failure == "call_budget" else 16,
            max_returned_characters=100 if failure == "character_budget" else 40000,
        )
    )
    event, sent, _, _ = execute(
        long_task(), action(long_task()), settings=settings, protocol=numbered
    )
    assert (
        not sent and event["model_calls"] == 0 and event["source_preparation"] is None
    )


@pytest.mark.parametrize(
    "mutation", ["quote", "unknown", "wrapper", "absence_duplicate"]
)
def test_original_terminal_gates_remain_strict(mutation):
    task = long_task()
    raw = action(task)
    if mutation == "quote":
        raw["citations"][0]["quote"] = "invented"
    elif mutation == "unknown":
        raw["citations"][0]["span_id"] = 999
    elif mutation == "wrapper":
        raw = {"answer": raw}
    else:
        raw.update(label="NotMentioned", citations=[], checked_span_ids=[0, 0])
    event, sent, _, _ = execute(task, raw, protocol=numbered)
    assert (
        len(sent) == 1
        and event["decision"]["status"] == "failed"
        and event["parameter_repairs"] == 0
    )


def test_failed_or_incomplete_read_cannot_build_numbered_source():
    task = long_task()
    session = DocumentTools(task)
    result = session.execute({"operation": "read_document", "start": 0, "length": 8000})
    with pytest.raises(ValueError, match="full returned original"):
        numbered.view(task, [result.model_dump(mode="json")])
