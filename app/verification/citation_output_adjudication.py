"""Experimental v5.1: distinguish assessment output fields from source metadata.

Only assessment instructions change. All v5 schemas and validation gates are reused.
"""

from app.verification import bound_adjudication as v5

ASSESSMENT = v5.ASSESSMENT
ADJUDICATION = v5.ADJUDICATION
Assessment = v5.Assessment
Adjudication = v5.Adjudication
ASSESS_INSTRUCTION = v5.ASSESS_INSTRUCTION
ASSESS_HINT = v5.ASSESS_HINT
JUDGE_INSTRUCTION = v5.JUDGE_INSTRUCTION
JUDGE_HINT = v5.JUDGE_HINT
CITATION_VIEW = v5.CITATION_VIEW
finish_assessment = v5.finish_assessment
finish_adjudication = v5.finish_adjudication
judgment_context = v5.judgment_context

OUTPUT_RULE = """
Assessment output field boundary: each item in proposal.citations must contain
exactly two keys: span_id and quote. The start, end and text fields in source tool
results and citation_view are input metadata, not output citation fields. Do not
copy those objects into your answer. Select the observed span_id and a verbatim
substring of that same span as quote; omit all offsets and all other keys.
This rule concerns proposal.citations only, not tool request parameters. Do not
change the outcome, omit necessary evidence or choose needs_review just to avoid
formatting a citation. All existing source and scope requirements still apply.
"""


def role_system(stage, mode):
    prompt = v5.role_system(stage, mode)
    return prompt + OUTPUT_RULE if stage == "assessment" else prompt
