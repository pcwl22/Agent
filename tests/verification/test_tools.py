import hashlib
import json
from concurrent.futures import ThreadPoolExecutor

import pytest

from app.verification.models import EvidenceSpan, VerificationInput
from app.verification.tools import DocumentTools, ToolLimits


@pytest.fixture
def document():
    pieces = [
        (
            90,
            "1. Definitions\r\n“Representatives” shall mean staff and professional advisers.",
        ),
        (
            4,
            "2. Access\r\nRepresentatives may read the files, subject to Section 6 and Section 6(b).",
        ),
        (70, "6. Retention\r\nA copy may be retained for insurance purposes. 中文🙂"),
        (1, "6.1 Destruction\r\nOther copies must be destroyed."),
        (42, "6(b) Notice\r\nSee Section 99 for further procedures."),
        (8, "The review project (“Purpose”) is limited to evaluation."),
    ]
    text = ""
    spans = []
    for span_id, piece in pieces:
        start = len(text)
        text += piece
        spans.append(EvidenceSpan(span_id=span_id, start=start, end=len(text)))
        text += "\r\n\r\n"
    return VerificationInput(
        case_id="synthetic:c:h",
        document_id="synthetic:c",
        hypothesis_id="h",
        hypothesis="Some copying is allowed.",
        text=text,
        spans=tuple(reversed(spans)),
        source_url="https://example.test/contract",
        document_sha256=hashlib.sha256(text.encode()).hexdigest(),
    )


def citation(task, span_id):
    span = next(s for s in task.spans if s.span_id == span_id)
    return {
        "span_id": span_id,
        "start": span.start,
        "end": span.end,
        "quote": task.text[span.start : span.end],
    }


def test_paging_preserves_unicode_crlf_and_hash(document):
    tools = DocumentTools(document)
    start = 0
    parts = []
    while start is not None:
        result = tools.execute(
            {"operation": "read_document", "start": start, "length": 60}
        )
        assert result.status == "ok"
        p = result.passages[0]
        assert p.text == document.text[p.start : p.end]
        assert result.document_sha256 == document.document_sha256
        parts.append(p.text)
        start = result.next_offset
    assert "".join(parts) == document.text


def test_neighbors_follow_source_order_not_numeric_ids(document):
    result = DocumentTools(document).execute(
        {"operation": "read_neighbors", "span_id": 70}
    )
    assert [p.span_id for p in result.passages] == [4, 70, 1]


def test_search_is_deterministic_and_no_match_is_empty(document):
    tools = DocumentTools(document)
    request = {"operation": "search_clauses", "query": "insurance purposes", "limit": 1}
    result = tools.execute(request)
    assert result.passages[0].span_id == 70
    assert tools.execute(request).passages == result.passages
    assert not tools.execute(
        {"operation": "search_clauses", "query": "zzzxxyy"}
    ).passages


def test_search_reports_omitted_results_without_truncating_passages(document):
    result = DocumentTools(document).execute(
        {"operation": "search_clauses", "query": "Representatives", "limit": 1}
    )
    assert result.total_matches == 2 and result.more_matches
    assert result.passages[0].text == citation(document, 90)["quote"]


def test_definitions_are_candidates_with_literal_source(document):
    tools = DocumentTools(document)
    result = tools.execute({"operation": "find_definitions", "term": "Representatives"})
    assert [p.span_id for p in result.passages] == [90]
    assert (
        tools.execute({"operation": "find_definitions", "term": "Purpose"})
        .passages[0]
        .span_id
        == 8
    )
    assert not tools.execute({"operation": "find_definitions", "term": "A.*"}).passages


def test_reference_numbers_are_exact_and_subclauses_preserved(document):
    tools = DocumentTools(document)
    result = tools.execute({"operation": "find_references", "span_id": 4})
    assert [(r.mention, r.target_span_ids) for r in result.references] == [
        ("Section 6", (70,)),
        ("Section 6(b)", (42,)),
    ]
    for ref in result.references:
        assert document.text[ref.start : ref.end] == ref.mention
    unresolved = tools.execute({"operation": "find_references", "span_id": 42})
    assert unresolved.references[0].status == "unresolved"


def test_citation_requires_observation_and_exact_source(document):
    tools = DocumentTools(document)
    cite = citation(document, 70)
    request = {"operation": "validate_evidence", "citations": [cite]}
    assert tools.execute(request).validations[0].error == "EVIDENCE_NOT_OBSERVED"
    tools.execute({"operation": "read_spans", "span_ids": [70]})
    assert tools.execute(request).validations[0].valid
    altered = {**cite, "quote": cite["quote"].replace("\r\n", "\n")}
    assert (
        tools.execute({"operation": "validate_evidence", "citations": [altered]})
        .validations[0]
        .error
        == "QUOTE_MISMATCH"
    )
    outside = {**cite, "start": cite["start"] - 1}
    assert (
        tools.execute({"operation": "validate_evidence", "citations": [outside]})
        .validations[0]
        .error
        == "QUOTE_OUTSIDE_SPAN"
    )


def test_adjacent_document_pages_can_cover_a_citation(document):
    tools = DocumentTools(document)
    cite = citation(document, 70)
    middle = (cite["start"] + cite["end"]) // 2
    tools.execute(
        {
            "operation": "read_document",
            "start": cite["start"],
            "length": middle - cite["start"],
        }
    )
    request = {"operation": "validate_evidence", "citations": [cite]}
    assert not tools.execute(request).validations[0].valid
    tools.execute(
        {"operation": "read_document", "start": middle, "length": cite["end"] - middle}
    )
    assert tools.execute(request).validations[0].valid


def test_budget_rejection_does_not_make_unreturned_text_visible(document):
    tools = DocumentTools(document, ToolLimits(max_returned_characters=5))
    result = tools.execute({"operation": "read_spans", "span_ids": [70]})
    assert result.error == "TOOL_CHARACTER_BUDGET" and not result.passages
    check = tools.execute(
        {"operation": "validate_evidence", "citations": [citation(document, 70)]}
    )
    assert check.validations[0].error == "EVIDENCE_NOT_OBSERVED"
    assert (
        tools.execute({"operation": "read_document", "length": 5}).passages[0].text
        == document.text[:5]
    )


def test_call_budget_is_atomic_and_event_storage_is_bounded(document):
    tools = DocumentTools(document, ToolLimits(max_calls=2))
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(
            pool.map(tools.execute, [{"operation": "read_document", "length": 1}] * 20)
        )
    assert sum(r.status == "ok" for r in results) == 2
    assert len(tools.events) == 3
    assert len({r.call_id for r in results if r.error == "TOOL_CALL_BUDGET"}) == 1


@pytest.mark.parametrize(
    "raw_request",
    [
        {"operation": "read_spans", "span_ids": [True]},
        {"operation": "read_document", "start": -1},
        {"operation": "search_clauses", "query": "   "},
        {"operation": "find_definitions", "term": "A", "gold_label": "Entailment"},
        {"operation": "exec", "command": "something"},
    ],
)
def test_invalid_requests_are_explicit_and_consume_calls(document, raw_request):
    tools = DocumentTools(document, ToolLimits(max_calls=1))
    assert tools.execute(raw_request).error == "INVALID_TOOL_ARGUMENTS"
    assert tools.execute({"operation": "read_document"}).error == "TOOL_CALL_BUDGET"


def test_schema_and_audit_hashes_have_no_labels(document):
    tools = DocumentTools(document)
    result = tools.execute({"operation": "read_spans", "span_ids": [90]})
    assert (
        tools.events[0].result_sha256
        == hashlib.sha256(result.model_dump_json().encode()).hexdigest()
    )
    serialized = json.dumps(tools.request_schema()) + result.model_dump_json()
    assert "gold_label" not in serialized and "hypothesis_id" not in serialized
    assert (
        tools.execute({"operation": "read_spans", "span_ids": [999]}).error
        == "UNKNOWN_SPAN_ID"
    )


def test_ambiguous_references_are_bounded_and_never_resolved_by_guess(document):
    data = document.model_dump()
    text = document.text
    spans = list(document.spans)
    for i in range(25):
        start = len(text)
        text += "6. Another candidate heading\r\n"
        spans.append(EvidenceSpan(span_id=1000 + i, start=start, end=len(text)))
    data.update(
        text=text,
        spans=spans,
        document_sha256=hashlib.sha256(text.encode()).hexdigest(),
    )
    task = VerificationInput.model_validate(data)
    result = DocumentTools(task).execute(
        {"operation": "find_references", "span_id": 4, "limit": 1}
    )
    ref = result.references[0]
    assert ref.status == "ambiguous" and ref.total_targets == 26
    assert len(ref.target_span_ids) == 20 and ref.more_targets
    assert result.total_matches == 2 and result.more_matches


def test_offline_demo_writes_auditable_transcript_without_model(document, tmp_path):
    from app.verification.tool_demo import demo

    inputs = tmp_path / "inputs.jsonl"
    inputs.write_text(document.model_dump_json() + "\n", encoding="utf-8")
    output = tmp_path / "demo"
    manifest = demo(inputs, output)
    assert manifest["model_calls"] == 0
    assert manifest["valid_quote_accepted"] and manifest["forged_quote_rejected"]
    transcript = json.loads((output / "transcript.json").read_text(encoding="utf-8"))
    events = json.loads((output / "events.json").read_text(encoding="utf-8"))
    assert len(transcript) == len(events) == manifest["calls"]
    assert (output / "request_schema.json").is_file()
