"""Bounded, document-local tools. Inputs contain no evaluator labels.

Search/definition/reference matches are candidates, never semantic verdicts.
All passages retain original Unicode offsets and exact source text.
"""

from __future__ import annotations

import hashlib
import re
from threading import RLock
from typing import Annotated, Literal

from pydantic import Field, StringConstraints, TypeAdapter, ValidationError

from app.verification.models import Record, SpanId, VerificationInput

VERSION = "document-tools-v1"
Positive = Annotated[int, Field(ge=1, strict=True)]
Count = Annotated[int, Field(ge=1, le=20, strict=True)]
Query = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)
]


class ReadDocument(Record):
    operation: Literal["read_document"]
    start: SpanId = 0
    length: Annotated[int, Field(ge=1, le=8000, strict=True)] = 2000


class ReadSpans(Record):
    operation: Literal["read_spans"]
    span_ids: tuple[SpanId, ...] = Field(min_length=1, max_length=20)


class SearchClauses(Record):
    operation: Literal["search_clauses"]
    query: Query
    limit: Count = 5


class ReadNeighbors(Record):
    operation: Literal["read_neighbors"]
    span_id: SpanId
    before: Annotated[int, Field(ge=0, le=3, strict=True)] = 1
    after: Annotated[int, Field(ge=0, le=3, strict=True)] = 1


class FindDefinitions(Record):
    operation: Literal["find_definitions"]
    term: Query
    limit: Count = 5


class FindReferences(Record):
    operation: Literal["find_references"]
    span_id: SpanId
    limit: Count = 10


class Citation(Record):
    span_id: SpanId
    start: SpanId
    end: Positive
    quote: str = Field(min_length=1, max_length=8000)


class ValidateEvidence(Record):
    operation: Literal["validate_evidence"]
    citations: tuple[Citation, ...] = Field(min_length=1, max_length=20)


ToolRequest = Annotated[
    ReadDocument
    | ReadSpans
    | SearchClauses
    | ReadNeighbors
    | FindDefinitions
    | FindReferences
    | ValidateEvidence,
    Field(discriminator="operation"),
]
REQUEST = TypeAdapter(ToolRequest)


class Passage(Record):
    span_id: SpanId | None
    start: SpanId
    end: Positive
    text: str


class ReferenceCandidate(Record):
    mention: str
    start: SpanId
    end: Positive
    target_span_ids: tuple[SpanId, ...]
    status: Literal["candidate", "ambiguous", "unresolved"]
    total_targets: int
    more_targets: bool = False


class CitationCheck(Record):
    span_id: SpanId
    valid: bool
    error: str | None = None


class ToolResult(Record):
    version: Literal["document-tools-v1"] = VERSION
    call_id: Positive
    operation: str
    document_id: str
    document_sha256: str
    status: Literal["ok", "invalid_request", "not_found", "budget_exceeded"]
    error: str | None = None
    passages: tuple[Passage, ...] = ()
    references: tuple[ReferenceCandidate, ...] = ()
    validations: tuple[CitationCheck, ...] = ()
    next_offset: SpanId | None = None
    total_matches: int = 0
    more_matches: bool = False
    returned_characters: int = 0


class ToolLimits(Record):
    max_calls: Annotated[int, Field(ge=1, le=1000, strict=True)] = 40
    max_returned_characters: Annotated[int, Field(ge=1, le=1_000_000, strict=True)] = (
        60000
    )


class ToolEvent(Record):
    call_id: Positive
    operation: str
    request_sha256: str | None
    result_sha256: str
    status: str
    returned_characters: int


def tokens(text: str) -> set[str]:
    return set(re.findall(r"\w+", text.casefold()))


class DocumentTools:
    """One case/session, serialized budget and visibility ledger across callers.

    Character budget covers returned source text and reference mentions, not
    control-envelope metadata. Errors never silently truncate source evidence.
    """

    def __init__(self, task: VerificationInput, limits: ToolLimits | None = None):
        if not isinstance(task, VerificationInput):
            raise TypeError("tools require a validated VerificationInput")
        self.task = task
        self.limits = limits or ToolLimits()
        self._spans = {span.span_id: span for span in task.spans}
        self._ordered = sorted(task.spans, key=lambda s: (s.start, s.end, s.span_id))
        self._events: list[ToolEvent] = []
        self._visible: list[tuple[int, int]] = []
        self._attempts = 0
        self._characters = 0
        self._lock = RLock()
        self._terminal: ToolResult | None = None

    @staticmethod
    def request_schema() -> dict:
        return REQUEST.json_schema()

    @property
    def events(self) -> tuple[ToolEvent, ...]:
        with self._lock:
            return tuple(self._events)

    @property
    def has_observed_source(self) -> bool:
        with self._lock:
            return bool(self._visible)

    @property
    def has_observed_full_document(self) -> bool:
        """Only complete source character coverage permits this mechanical claim."""
        with self._lock:
            return bool(self.task.text) and any(
                start == 0 and end == len(self.task.text)
                for start, end in self._visible
            )

    def check_span_visibility(
        self, span_ids: tuple[int, ...]
    ) -> tuple[CitationCheck, ...]:
        """Controller gate: full cited spans must have been returned to this session.

        This does not fetch text, spend a tool call, or assess semantic support.
        It remains available when the model's tool budget is exhausted.
        """
        with self._lock:
            checks = []
            for span_id in span_ids:
                span = self._spans.get(span_id)
                error = (
                    "UNKNOWN_SPAN_ID"
                    if span is None
                    else (
                        None
                        if any(
                            start <= span.start and span.end <= end
                            for start, end in self._visible
                        )
                        else "EVIDENCE_NOT_OBSERVED"
                    )
                )
                checks.append(
                    CitationCheck(span_id=span_id, valid=error is None, error=error)
                )
            return tuple(checks)

    def _passage(self, span_id: int) -> Passage:
        span = self._spans[span_id]
        return Passage(
            span_id=span_id,
            start=span.start,
            end=span.end,
            text=self.task.text[span.start : span.end],
        )

    def _remember(self, passage: Passage):
        ranges = sorted([*self._visible, (passage.start, passage.end)])
        merged = []
        for start, end in ranges:
            if merged and start <= merged[-1][1]:
                merged[-1] = (merged[-1][0], max(end, merged[-1][1]))
            else:
                merged.append((start, end))
        self._visible = merged

    def execute(self, raw_request: object) -> ToolResult:
        with self._lock:
            if self._terminal is not None:
                return self._terminal
            self._attempts += 1
            common = {
                "call_id": self._attempts,
                "operation": "invalid",
                "document_id": self.task.document_id,
                "document_sha256": self.task.document_sha256,
            }
            request_hash = None
            try:
                request = REQUEST.validate_python(raw_request)
                common["operation"] = request.operation
                request_hash = hashlib.sha256(
                    request.model_dump_json().encode()
                ).hexdigest()
            except ValidationError:
                request = None
            if self._attempts > self.limits.max_calls:
                result = ToolResult(
                    **common, status="budget_exceeded", error="TOOL_CALL_BUDGET"
                )
            elif request is None:
                result = ToolResult(
                    **common, status="invalid_request", error="INVALID_TOOL_ARGUMENTS"
                )
            else:
                try:
                    payload = self._dispatch(request)
                    size = sum(len(p.text) for p in payload.get("passages", ())) + sum(
                        len(r.mention) for r in payload.get("references", ())
                    )
                    if self._characters + size > self.limits.max_returned_characters:
                        result = ToolResult(
                            **common,
                            status="budget_exceeded",
                            error="TOOL_CHARACTER_BUDGET",
                        )
                    else:
                        result = ToolResult(
                            **common, status="ok", returned_characters=size, **payload
                        )
                        self._characters += size
                        for passage in result.passages:
                            self._remember(passage)
                except KeyError:
                    result = ToolResult(
                        **common, status="not_found", error="UNKNOWN_SPAN_ID"
                    )
                except ValueError:
                    result = ToolResult(
                        **common,
                        status="invalid_request",
                        error="INVALID_RANGE_OR_QUERY",
                    )
            self._events.append(
                ToolEvent(
                    call_id=result.call_id,
                    operation=result.operation,
                    request_sha256=request_hash,
                    result_sha256=hashlib.sha256(
                        result.model_dump_json().encode()
                    ).hexdigest(),
                    status=result.status,
                    returned_characters=result.returned_characters,
                )
            )
            if result.error == "TOOL_CALL_BUDGET":
                self._terminal = result
            return result

    def _dispatch(self, request) -> dict:
        if isinstance(request, ReadDocument):
            if request.start >= len(self.task.text):
                raise ValueError("range outside document")
            end = min(request.start + request.length, len(self.task.text))
            return {
                "passages": (
                    Passage(
                        span_id=None,
                        start=request.start,
                        end=end,
                        text=self.task.text[request.start : end],
                    ),
                ),
                "next_offset": end if end < len(self.task.text) else None,
            }
        if isinstance(request, ReadSpans):
            if len(set(request.span_ids)) != len(request.span_ids):
                raise ValueError("duplicate spans")
            return {"passages": tuple(self._passage(i) for i in request.span_ids)}
        if isinstance(request, ReadNeighbors):
            if request.span_id not in self._spans:
                raise KeyError(request.span_id)
            index = next(
                i for i, s in enumerate(self._ordered) if s.span_id == request.span_id
            )
            selected = self._ordered[
                max(0, index - request.before) : index + request.after + 1
            ]
            return {"passages": tuple(self._passage(s.span_id) for s in selected)}
        if isinstance(request, SearchClauses):
            query = tokens(request.query)
            if not query:
                raise ValueError("no search terms")
            ranked = []
            for span in self._ordered:
                text = self.task.text[span.start : span.end]
                overlap = len(query & tokens(text))
                if overlap:
                    # Transparent lexical baseline; no embeddings, gold or label tuning.
                    score = overlap / len(query) + int(
                        request.query.casefold() in text.casefold()
                    )
                    ranked.append((-score, span.start, span.span_id))
            ranked.sort()
            return {
                "passages": tuple(
                    self._passage(item[2]) for item in ranked[: request.limit]
                ),
                "total_matches": len(ranked),
                "more_matches": len(ranked) > request.limit,
            }
        if isinstance(request, FindDefinitions):
            term = r"\s+".join(re.escape(part) for part in request.term.split())
            pattern = re.compile(
                rf"(?<!\w){term}[\"'”’]?\s+(?:shall\s+mean|means|includes|refers\s+to)\b|\(\s*(?:the\s+)?[\"'“‘]{term}[\"'”’]\s*\)",
                re.IGNORECASE,
            )
            matches = [
                s.span_id
                for s in self._ordered
                if pattern.search(self.task.text[s.start : s.end])
            ]
            return {
                "passages": tuple(self._passage(i) for i in matches[: request.limit]),
                "total_matches": len(matches),
                "more_matches": len(matches) > request.limit,
            }
        if isinstance(request, FindReferences):
            source = self._spans[request.span_id]
            text = self.task.text[source.start : source.end]
            references = []
            pattern = r"\b(?:section|clause|article|paragraph)\s+(\d+(?:\.\d+)*(?:\([a-z0-9]+\))*|[IVXLCDM]+)(?![\w(]|\.\d)"
            for match in re.finditer(pattern, text, re.IGNORECASE):
                number = re.escape(match[1])
                heading = re.compile(
                    rf"^\s*(?:(?:section|clause|article|paragraph)\s+)?{number}(?:\.(?=\s)|(?=\s|[:)]|$))",
                    re.IGNORECASE | re.MULTILINE,
                )
                candidates = tuple(
                    s.span_id
                    for s in self._ordered
                    if s.span_id != source.span_id
                    and heading.search(self.task.text[s.start : s.end])
                )
                references.append(
                    ReferenceCandidate(
                        mention=match[0],
                        start=source.start + match.start(),
                        end=source.start + match.end(),
                        target_span_ids=candidates[:20],
                        total_targets=len(candidates),
                        more_targets=len(candidates) > 20,
                        status="candidate"
                        if len(candidates) == 1
                        else "ambiguous"
                        if candidates
                        else "unresolved",
                    )
                )
            return {
                "references": tuple(references[: request.limit]),
                "total_matches": len(references),
                "more_matches": len(references) > request.limit,
            }
        if isinstance(request, ValidateEvidence):
            checks = []
            for citation in request.citations:
                span = self._spans.get(citation.span_id)
                if span is None:
                    error = "UNKNOWN_SPAN_ID"
                elif not span.start <= citation.start < citation.end <= span.end:
                    error = "QUOTE_OUTSIDE_SPAN"
                elif self.task.text[citation.start : citation.end] != citation.quote:
                    error = "QUOTE_MISMATCH"
                elif not any(
                    start <= citation.start and citation.end <= end
                    for start, end in self._visible
                ):
                    error = "EVIDENCE_NOT_OBSERVED"
                else:
                    error = None
                checks.append(
                    CitationCheck(
                        span_id=citation.span_id, valid=error is None, error=error
                    )
                )
            return {"validations": tuple(checks)}
        raise ValueError("unknown operation")
