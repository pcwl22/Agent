"""Experimental v5: source-bound quotations and explicit candidate outcomes.

These gates establish quotation identity and selection consistency, not entailment.
"""

import hashlib
import json
from typing import Annotated, Literal

from pydantic import Field, TypeAdapter

from app.verification import compact_adjudication as v3
from app.verification import scoped_adjudication as v4
from app.verification.adjudication import visible
from app.verification.agent import (
    V4_INSTRUCTIONS,
    AgentProtocol,
    ReviewAction,
    ToolAction,
    execute_agent,
)
from app.verification.models import Record, SpanId, VerificationDecision
from app.verification.source_view import VERSION as VIEW_VERSION

CITATION_VIEW = True
Outcome = Literal["Entailment", "Contradiction", "NotMentioned", "needs_review"]


class SpanQuote(Record):
    span_id: SpanId
    quote: str = Field(min_length=1, max_length=600)


class SupportedProposal(Record):
    outcome: Literal["Entailment", "Contradiction"]
    citations: tuple[SpanQuote, ...] = Field(min_length=1, max_length=20)
    reason: str = Field(min_length=1, max_length=1000)


Answer = Annotated[
    SupportedProposal | v4.AbsenceProposal, Field(discriminator="outcome")
]
Proposal = Annotated[
    SupportedProposal | v4.AbsenceProposal | v3.ReviewProposal,
    Field(discriminator="outcome"),
]


class Assessment(Record):
    kind: Literal["assessment"]
    proposal: Proposal


class Adjudication(Record):
    kind: Literal["adjudication"]
    candidate: Literal["initial", "proposal", "review"]
    outcome: Outcome
    reason: str = Field(min_length=1, max_length=1000)


class InitialDecision(Record):
    kind: Literal["decision"]
    answer: Answer


ASSESSMENT = TypeAdapter(
    Annotated[ToolAction | Assessment, Field(discriminator="kind")]
)
ADJUDICATION = TypeAdapter(
    Annotated[ToolAction | Adjudication, Field(discriminator="kind")]
)
INITIAL = TypeAdapter(
    Annotated[ToolAction | InitialDecision | ReviewAction, Field(discriminator="kind")]
)
ASSESS_INSTRUCTION = (
    "Inspect source and submit a proposal with exact span-bound quotations."
)
ASSESS_HINT = "submit one assessment with a proposal."
JUDGE_INSTRUCTION = "Select a candidate and copy its exact outcome; unresolved is needs_review, never NotMentioned."
JUDGE_HINT = "submit one adjudication with candidate, outcome and reason."
QUOTE_RULES = """citation_view maps fully returned source to exact original span IDs and text.
It repeats observed source for identification only; it is not new evidence or a verdict.
For Entailment/Contradiction supply nonempty citations: each has span_id and a short
verbatim quote from THAT span, without ellipses, paraphrase or text from another span.
Use each ID once and include every necessary scope/exception span. The controller
derives final evidence_span_ids; do not submit that field yourself. Exact quote matching
does not prove support: still check the proposition and scope against original source.
For NotMentioned supply relevant fully read checked_span_ids and reason; no citations.
An empty positive citation list is invalid even when the reason describes evidence.
"""
JUDGE_RULES = """No further tools. handoff.context.candidates contains immutable alternatives.
Choose candidate=initial to retain the exact original decision, proposal to adopt the
exact assessed proposal, or review to leave the task unresolved. Copy that candidate's
outcome exactly in your action. needs_review is NOT NotMentioned: the former has no
label. Read the structured outcome, not an outcome you infer from the reason text.
The controller rejects inconsistent candidate/outcome pairs, without changing the
choice or falling back. Judge the whole answer, source support and citation completeness.
Do not prefer the later answer. A matching quotation only proves its location.
"""


def system(stage, mode="reviewer"):
    if stage not in {"initial", "assessment", "adjudication"} or mode not in {
        "self",
        "reviewer",
    }:
        raise ValueError("unknown bound role")
    schema = {
        "initial": INITIAL,
        "assessment": ASSESSMENT,
        "adjudication": ADJUDICATION,
    }[stage]
    identity = (
        "Continue your own investigation.\n"
        if mode == "self"
        else f"You are a fresh-context {stage} agent.\n"
    )
    rule = JUDGE_RULES if stage == "adjudication" else QUOTE_RULES + v4.ABSENCE_RULE
    if stage == "initial":
        rule += "Submit kind=decision with answer, or kind=review with reason when unresolved.\n"
    elif stage == "assessment":
        rule += "Submit kind=assessment with one proposal; outcome=needs_review uses only outcome and reason.\n"
    return (
        v3.COMMON
        + identity
        + v4.SCOPE_RULES
        + rule
        + V4_INSTRUCTIONS.split("The final available step")[0]
        + "\nAction JSON Schema:\n"
        + json.dumps(schema.json_schema(), ensure_ascii=False)
    )


role_system = system


def proposal_decision(task, proposal, session):
    if not isinstance(proposal, SupportedProposal):
        return v3.proposal_decision(task, proposal, session)
    ids = tuple(c.span_id for c in proposal.citations)
    visible(ids, session)
    spans = {s.span_id: s for s in task.spans}
    for c in proposal.citations:
        span = spans[c.span_id]
        if not c.quote.strip() or c.quote not in task.text[span.start : span.end]:
            raise ValueError("quote is not in the cited span")
    return VerificationDecision(
        case_id=task.case_id,
        status="completed",
        label=proposal.outcome,
        evidence_span_ids=ids,
        reason=proposal.reason,
    )


def finish_assessment(action, task, session, *, initial):
    initial.check_input(task)
    visible(initial.evidence_span_ids, session)
    return proposal_decision(task, action.proposal, session), action.model_dump(
        mode="json"
    )


def outcome(decision):
    if decision.status not in {"completed", "needs_review"}:
        raise ValueError("ineligible candidate")
    return decision.label if decision.status == "completed" else "needs_review"


def judgment_context(draft, report):
    return {
        "candidates": {
            "initial": {
                "outcome": outcome(draft),
                "decision": draft.model_dump(mode="json"),
            },
            "proposal": {
                "outcome": report.proposal.outcome,
                "assessment": report.model_dump(mode="json"),
            },
            "review": {"outcome": "needs_review"},
        }
    }


def finish_adjudication(action, task, session, *, initial, assessment):
    initial.check_input(task)
    visible(initial.evidence_span_ids, session)
    candidate = proposal_decision(task, assessment.proposal, session)
    selected = {
        "initial": initial,
        "proposal": candidate,
        "review": VerificationDecision(
            case_id=task.case_id, status="needs_review", reason=action.reason
        ),
    }[action.candidate]
    if action.outcome != outcome(selected):
        raise ValueError("selected candidate outcome mismatch")
    return selected, action.model_dump(mode="json")


def finish_initial(action, task, session):
    decision = (
        VerificationDecision(
            case_id=task.case_id, status="needs_review", reason=action.reason
        )
        if isinstance(action, ReviewAction)
        else proposal_decision(task, action.answer, session)
    )
    return decision, action.model_dump(mode="json")


def execute_initial(task, provider, config, budget, *, settings):
    return execute_agent(
        task,
        provider,
        config,
        budget,
        settings=settings,
        policy="v4",
        protocol=AgentProtocol(
            system("initial"),
            INITIAL,
            "submit a decision with answer or a review with reason.",
            finish_initial,
            citation_view=True,
        ),
    )


def initial_profile(settings):
    prompt = system("initial")
    return {
        "name": "single-agent-tools",
        "prompt_version": "bound-initial-v5",
        "prompt_sha256": hashlib.sha256(prompt.encode()).hexdigest(),
        "settings": {
            "mode": "agent",
            **settings.model_dump(),
            "policy": {"system": prompt, "citation_view": VIEW_VERSION},
        },
    }
