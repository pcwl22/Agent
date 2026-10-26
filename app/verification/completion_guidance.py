"""Opt-in initial prompt guidance; original action, source and budget gates remain."""

import hashlib

from app.verification import bound_adjudication as bound
from app.verification.agent import AgentProtocol, execute_agent
from app.verification.native_actions import NativeActionProvider

VERSION = "completion-guided-initial/v1"
GUIDANCE = """
Completion and budget semantics:
remaining_case_model_calls and remaining_steps_including_this INCLUDE THIS response.
When either is 1, you can and should submit the terminal decision in THIS response
if the observed source supports a defensible conclusion. phase=final forbids tools;
it does NOT forbid a decision, and no additional model turn is needed to submit it.
Do not choose review just because this is the last available response. Choose review
only when evidence or interpretation remains unresolved, and name that actual gap.
Once sufficient source has been fully read, submit the decision promptly. Further
tools should resolve a specific missing scope, exception, or explicit cross-reference;
do not repeat reads or find_references without an actual unresolved source question.
This guidance never supplies a verdict. Preserve exact citations and source visibility.
"""
TERMINAL_HINT = (
    "submit a decision with answer in THIS available response when observed evidence "
    "is sufficient, or a review with reason only for an actual unresolved evidence "
    "or interpretation gap. Remaining calls and steps INCLUDE THIS response: "
    "phase=final or remaining=1 still permits this terminal decision and needs "
    "no further model call."
)


def system(stage="initial"):
    if stage != "initial":
        raise ValueError("completion guidance supports only the initial protocol")
    return bound.system("initial") + GUIDANCE


def execute_initial(task, provider, config, budget, *, settings):
    return execute_agent(
        task,
        provider,
        config,
        budget,
        settings=settings,
        policy="v4",
        protocol=AgentProtocol(
            system(),
            bound.INITIAL,
            TERMINAL_HINT,
            bound.finish_initial,
            citation_view=True,
        ),
    )


class CompletionGuidedProvider(NativeActionProvider):
    def __init__(self, config, **kwargs):
        super().__init__(config, **kwargs)
        key = hashlib.sha256(system().encode()).hexdigest()
        self._formats[key] = {
            "type": "json_schema",
            "json_schema": {
                "name": "contract_initial",
                "strict": True,
                "schema": bound.INITIAL.json_schema(),
            },
        }

    def public(self):
        result = super().public()
        result["transport"]["initial_prompt_protocol"] = VERSION
        result["transport"]["initial_prompt_sha256"] = hashlib.sha256(
            system().encode()
        ).hexdigest()
        return result
