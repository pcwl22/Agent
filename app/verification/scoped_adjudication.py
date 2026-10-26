"""Experimental v4: explicit scope checks and source-bounded absence inspection.

Reuse v3's immutable selection and visibility gates; never change frozen v3 prompts.
The controller validates structure and observed source, not semantic correctness.
"""

import json
from typing import Annotated, Literal

from pydantic import Field, TypeAdapter

from app.verification import compact_adjudication as v3
from app.verification.agent import V4_INSTRUCTIONS, ToolAction
from app.verification.models import Record, SpanId

# Explicit exports implement the protocol_module interface using unchanged v3 gates.
ADJUDICATION = v3.ADJUDICATION
ASSESS_HINT = v3.ASSESS_HINT
ASSESS_INSTRUCTION = v3.ASSESS_INSTRUCTION
JUDGE_HINT = v3.JUDGE_HINT
JUDGE_INSTRUCTION = v3.JUDGE_INSTRUCTION
Adjudication = v3.Adjudication
controller_changes = v3.controller_changes
finish_adjudication = v3.finish_adjudication
finish_assessment = v3.finish_assessment
judgment_context = v3.judgment_context


class AbsenceProposal(v3.AbsenceProposal):
    # Not a per-tool request: multiple reads may inspect more than 20 spans.
    # Inherited finish gates still require distinct, known, fully observed IDs.
    checked_span_ids: tuple[SpanId, ...] = Field(min_length=1)


Proposal = Annotated[
    v3.SupportedProposal | AbsenceProposal | v3.ReviewProposal,
    Field(discriminator="outcome"),
]


class Assessment(Record):
    kind: Literal["assessment"]
    proposal: Proposal


ASSESSMENT = TypeAdapter(
    Annotated[ToolAction | Assessment, Field(discriminator="kind")]
)

SCOPE_RULES = """Match the exact proposition, not just a topic or nearby wording.
Before selecting a label, compare the actor, action/right, information category,
quantifier, time/trigger and conditions of the hypothesis with the source.
Access to information and an intellectual-property license are different rights;
neither implies the other without contractual text connecting them.
For 'some ... in some circumstances', an explicit applicable permission can support
the claim. A restriction limited to one condition does not deny every circumstance.
For contradiction, identify an incompatible rule for the SAME proposition and scope.
An unconditional prohibition can contradict permission; do not default to NotMentioned
when that prohibition is explicit. Follow relevant definitions and exceptions.
A consent precondition is not evidence that consent was granted. Distinguish explicit
authorization under a condition from merely prohibiting conduct without consent.
A return instruction triggered by a request may concern a designated subset; a rule
at termination may have another scope. Do not transfer either rule to an unstated time,
actor or information category, or infer an unstated retention exception.
NotMentioned requires that neither support nor conflict is established after inspecting
the relevant source. Lack of an express permission alone is not a prohibition; lack
of an express prohibition alone is not permission. Use review for unresolved ambiguity.
Summarize the decisive scope match or mismatch in the existing brief reason field.
"""

ABSENCE_RULE = """checked_span_ids records relevant fully read spans across ALL reads.
It is not limited by the 20-span limit of a single read_spans tool request. Include
distinct relevant IDs only. Visibility checks do not prove relevance or exhaustive search.
"""


def role_system(stage, mode):
    if stage not in {"assessment", "adjudication"} or mode not in {"self", "reviewer"}:
        raise ValueError("unknown scoped role")
    identity = (
        "Continue your own investigation in the current stage.\n"
        if mode == "self"
        else f"You are a fresh-context evidence {stage} agent.\n"
    )
    schema = ASSESSMENT if stage == "assessment" else ADJUDICATION
    return (
        v3.COMMON
        + identity
        + SCOPE_RULES
        + (v3.ASSESS_RULES + ABSENCE_RULE if stage == "assessment" else v3.JUDGE_RULES)
        + V4_INSTRUCTIONS.split("The final available step")[0]
        + "\nAction JSON Schema:\n"
        + json.dumps(schema.json_schema(), ensure_ascii=False)
    )
