"""Explicit JSON-only prompt, unchanged SSE and strict source decision gates."""

from app.verification import flat_citations as flat
from app.verification import single_source as single
from app.verification import single_stream as stream
from app.verification.agent import AgentProtocol, execute_agent

VERSION = "single-original-stream-json/v2"
INITIAL = single.INITIAL
binding = stream.binding
audit_transport = stream.audit_transport
audit_stages = single.audit_stages
FORMAT_RULES = (
    "\nOutput format requirement: Your entire response content must be one directly "
    "parseable JSON object. The first non-whitespace character must be { and the "
    "last must be }. Never wrap JSON in Markdown code fences, including ```json "
    "or ```. Do not add any prose, headings or text before or after the object. "
    "Return exactly the five schema fields status, label, citations, checked_span_ids "
    "and reason. Put explanations only inside reason. All existing source, label "
    "and citation rules still apply.\n"
)


def system():
    return single.system() + FORMAT_RULES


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
            single.INSTRUCTION,
            single.finish_initial,
            citation_view=True,
            select_stage=flat.select_stage,
            prepare_source=single.prepare_source,
            prepare_source_history="prepared_view_only",
        ),
    )
    event["citation_position_checks"] = single.checks_from_event(task, event)
    event["source_presentation"] = single.VERSION
    return event


class FlatCitationProvider(stream.FlatCitationProvider):
    protocol_version = VERSION
    prompt = staticmethod(system)
