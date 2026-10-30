"""Versioned, label-free task inputs and independently validated decisions."""

from __future__ import annotations

import hashlib
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

Label = Literal["Entailment", "Contradiction", "NotMentioned"]
LABELS: tuple[Label, ...] = ("Entailment", "Contradiction", "NotMentioned")
Split = Literal["train", "dev", "test"]
SpanId = Annotated[int, Field(ge=0, strict=True)]


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class EvidenceSpan(Record):
    span_id: int = Field(ge=0, strict=True)
    start: int = Field(ge=0, strict=True)
    end: int = Field(gt=0, strict=True)

    @model_validator(mode="after")
    def ordered(self) -> Self:
        if self.start >= self.end:
            raise ValueError("span must have start < end")
        return self


class VerificationInput(Record):
    schema_version: Literal["contract-verification-input/v1"] = (
        "contract-verification-input/v1"
    )
    case_id: str = Field(min_length=1)
    document_id: str = Field(min_length=1)
    hypothesis_id: str = Field(min_length=1)
    hypothesis: str = Field(min_length=1)
    text: str = Field(min_length=1)
    spans: tuple[EvidenceSpan, ...]
    source_url: str
    document_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")

    @model_validator(mode="after")
    def validate_document(self) -> Self:
        if (
            hashlib.sha256(self.text.encode("utf-8")).hexdigest()
            != self.document_sha256
        ):
            raise ValueError("document hash mismatch")
        ids = [span.span_id for span in self.spans]
        if len(ids) != len(set(ids)):
            raise ValueError("duplicate span IDs")
        if any(span.end > len(self.text) for span in self.spans):
            raise ValueError("span exceeds original document")
        return self


class GoldLabel(Record):
    """Evaluator-owned data. Never pass this object to an agent or model."""

    case_id: str = Field(min_length=1)
    document_id: str = Field(min_length=1)
    hypothesis_id: str = Field(min_length=1)
    split: Split
    label: Label
    evidence_span_ids: tuple[SpanId, ...]

    @model_validator(mode="after")
    def validate_evidence(self) -> Self:
        if any(type(item) is not int or item < 0 for item in self.evidence_span_ids):
            raise ValueError("gold span IDs must be nonnegative integers")
        if len(self.evidence_span_ids) != len(set(self.evidence_span_ids)):
            raise ValueError("duplicate gold span IDs")
        if (self.label == "NotMentioned") != (not self.evidence_span_ids):
            raise ValueError("only NotMentioned has no gold evidence")
        return self


class VerificationDecision(Record):
    schema_version: Literal["contract-verification-decision/v1"] = (
        "contract-verification-decision/v1"
    )
    case_id: str = Field(min_length=1)
    status: Literal["completed", "abstained", "needs_review", "failed"]
    label: Label | None = None
    evidence_span_ids: tuple[SpanId, ...] = ()
    reason: str = Field(default="", max_length=2000)

    @model_validator(mode="after")
    def validate_status(self) -> Self:
        if any(type(item) is not int or item < 0 for item in self.evidence_span_ids):
            raise ValueError("span IDs must be nonnegative integers")
        if len(self.evidence_span_ids) != len(set(self.evidence_span_ids)):
            raise ValueError("duplicate evidence span IDs")
        if self.status == "completed":
            if self.label is None:
                raise ValueError("completed decisions need a label")
            if (self.label == "NotMentioned") != (not self.evidence_span_ids):
                raise ValueError(
                    "completed supported/contradicted claims need evidence; NotMentioned must not cite evidence"
                )
        elif (
            self.label is not None or self.evidence_span_ids or not self.reason.strip()
        ):
            raise ValueError(
                "non-completed decisions need a reason and must not contain a verdict or evidence"
            )
        return self

    def check_input(self, task: VerificationInput) -> None:
        if self.case_id != task.case_id:
            raise ValueError("decision belongs to a different case")
        available = {span.span_id for span in task.spans}
        if not set(self.evidence_span_ids) <= available:
            raise ValueError("decision cites unknown span IDs")
