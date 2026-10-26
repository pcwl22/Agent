"""Opt-in exact span coordinates, retained and checked; never strip invalid fields."""

import json
from typing import Annotated, Self

from pydantic import Field, TypeAdapter, ValidationError, model_validator

from app.verification import bound_adjudication as bound
from app.verification import staged_actions as staged
from app.verification.agent import (
    ActionStage,
    AgentProtocol,
    ReviewAction,
    ToolAction,
    execute_agent,
)
from app.verification.baseline import unique_json
from app.verification.provider import ProviderError

VERSION = "source-staged-coordinate-citations/v1"


class PositionedQuote(bound.SpanQuote):
    start: int = Field(ge=0, strict=True)
    end: int = Field(gt=0, strict=True)

    @model_validator(mode="after")
    def ordered(self) -> Self:
        if self.start >= self.end:
            raise ValueError("citation coordinates must have start < end")
        return self


class SupportedProposal(bound.SupportedProposal):
    citations: tuple[bound.SpanQuote | PositionedQuote, ...] = Field(
        min_length=1, max_length=20
    )


class InitialDecision(bound.InitialDecision):
    answer: Annotated[
        SupportedProposal | bound.v4.AbsenceProposal, Field(discriminator="outcome")
    ]


INITIAL = TypeAdapter(
    Annotated[ToolAction | InitialDecision | ReviewAction, Field(discriminator="kind")]
)
DECISION = TypeAdapter(
    Annotated[InitialDecision | ReviewAction, Field(discriminator="kind")]
)
SCHEMAS = {"evidence": staged.EVIDENCE, "decision": DECISION}
POSITION_RULE = """
Citation coordinates are optional metadata, never new evidence or a verdict.
A citation has span_id and quote, optionally BOTH start and end. If present,
start/end are strict integers and must equal the ORIGINAL FULL SPAN boundaries
identified by span_id, NOT substring quote offsets. Do not copy source_start/source_end
as extra field names. No null, one-sided, invented or mismatching coordinates.
Every quote must still exactly match that fully read original span. Unknown fields
remain forbidden. No coordinates is equally valid; never invent them to satisfy schema.
"""


def system(stage="initial"):
    if stage != "initial":
        raise ValueError("coordinate citations support only initial")
    prompt = staged.system()
    old = json.dumps(staged.DECISION.json_schema(), ensure_ascii=False)
    assert old in prompt
    return (
        prompt.replace(old, json.dumps(DECISION.json_schema(), ensure_ascii=False))
        + POSITION_RULE
    )


def select_stage(session, final_only):
    stage = staged.select_stage(session, final_only)
    return ActionStage(
        stage.name, SCHEMAS[stage.name], stage.terminal_hint, stage.allow_tools
    )


def position_checks(action, task):
    if not isinstance(action, InitialDecision) or not isinstance(
        action.answer, SupportedProposal
    ):
        return []
    spans = {s.span_id: s for s in task.spans}
    checks = []
    for citation in action.answer.citations:
        if isinstance(citation, PositionedQuote):
            span = spans.get(citation.span_id)
            checks.append(
                {
                    "span_id": citation.span_id,
                    "start": citation.start,
                    "end": citation.end,
                    "expected_start": span.start if span else None,
                    "expected_end": span.end if span else None,
                    "valid": span is not None
                    and (citation.start, citation.end) == (span.start, span.end),
                }
            )
    return checks


def finish_initial(action, task, session):
    if not all(c["valid"] for c in position_checks(action, task)):
        raise ValueError("citation coordinates differ from original span")
    # Inherits exact quote, duplicate-ID, visibility and absence gates. All raw
    # optional metadata stays in protocol_output; only standard decision is derived.
    return bound.finish_initial(action, task, session)


def checks_from_event(task, event):
    if not event["attempts"] or "content" not in event["attempts"][-1]:
        return []
    try:
        value = json.loads(
            event["attempts"][-1]["content"], object_pairs_hook=unique_json
        )
        action = INITIAL.validate_python(value)
    except (ValueError, TypeError, ValidationError):
        return []
    return position_checks(action, task)


def execute_initial(task, provider, config, budget, *, settings):
    event = execute_agent(
        task,
        provider,
        config,
        budget,
        settings=settings,
        policy="v4",
        protocol=AgentProtocol(
            system(),
            INITIAL,
            staged.INSTRUCTIONS["decision"],
            finish_initial,
            citation_view=True,
            select_stage=select_stage,
        ),
    )
    event["citation_position_checks"] = checks_from_event(task, event)
    return event


def stage_in_prompt(messages):
    if not messages or messages[0] != {"role": "system", "content": system()}:
        raise ProviderError("UNKNOWN_ACTION_PROTOCOL")
    try:
        control = json.loads(messages[-1]["content"])["controller"]
        name = control["action_stage"]
        if messages[-1]["role"] != "user" or name not in SCHEMAS:
            raise ValueError("invalid stage")
    except (ValueError, TypeError, KeyError):
        raise ProviderError("UNKNOWN_ACTION_STAGE") from None
    return name


class CoordinateActionProvider(staged.StagedActionProvider):
    protocol_version = VERSION
    schemas = SCHEMAS
    prompt = staticmethod(system)
    stage_from_prompt = staticmethod(stage_in_prompt)


def audit_stages(task, event, limits, config):
    staged.audit_stages(task, event, limits, config)
    if event.get("citation_position_checks") != checks_from_event(task, event):
        raise ValueError("citation position audit differs from raw action")
