"""Opt-in full-source evidence stage followed by a strictly terminal action stage."""

import hashlib
import json
from copy import deepcopy
from typing import Annotated

from pydantic import Field, TypeAdapter

from app.verification import bound_adjudication as bound
from app.verification.agent import (
    ActionStage,
    AgentProtocol,
    ReviewAction,
    ToolAction,
    execute_agent,
)
from app.verification.baseline import unique_json
from app.verification.native_actions import NativeActionProvider
from app.verification.provider import ProviderError, native_action_options
from app.verification.request_journal import fingerprint

VERSION = "source-staged-initial/v1"
EVIDENCE = TypeAdapter(
    Annotated[ToolAction | ReviewAction, Field(discriminator="kind")]
)
DECISION = TypeAdapter(
    Annotated[bound.InitialDecision | ReviewAction, Field(discriminator="kind")]
)
SCHEMAS = {"evidence": EVIDENCE, "decision": DECISION}
INSTRUCTIONS = {
    "evidence": "Read original source with one tool, or submit review with the actual evidence gap. No decision in this stage. Read complete document coverage within budgets, including scope, exceptions and references. Do not repeat fully returned reads.",
    "decision": "Submit decision with answer using observed original evidence, or review with an actual unresolved interpretation or coverage gap. No tools. THIS response is available for the terminal action; no further model call is needed. Full source coverage proves availability, not semantic support.",
}


def system(stage="initial"):
    if stage != "initial":
        raise ValueError("source-staged supports only initial")
    # Keep source and semantic rules, without advertising a competing union schema.
    rules = bound.system("initial").split("\nAction JSON Schema:\n")[0]
    return (
        rules
        + "\nController action_stage owns the allowed action schema. Source coverage "
        "is measured locally, never declared by you. evidence permits only tool/review; "
        "decision permits only decision/review. The controller switches to decision "
        "after full original document character coverage or the last available response. "
        "A covered document can still be ambiguous: use review for that actual gap.\n"
        + "\n".join(
            f"{name} stage: {INSTRUCTIONS[name]}\nSchema: "
            + json.dumps(schema.json_schema(), ensure_ascii=False)
            for name, schema in SCHEMAS.items()
        )
    )


def select_stage(session, final_only):
    name = (
        "decision" if final_only or session.has_observed_full_document else "evidence"
    )
    return ActionStage(name, SCHEMAS[name], INSTRUCTIONS[name], name == "evidence")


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
            INSTRUCTIONS["decision"],
            bound.finish_initial,
            citation_view=True,
            select_stage=select_stage,
        ),
    )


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


class StagedActionProvider(NativeActionProvider):
    protocol_version = VERSION
    schemas = SCHEMAS
    prompt = staticmethod(system)
    stage_from_prompt = staticmethod(stage_in_prompt)
    initial_schema_stage = "evidence"

    def __init__(self, config, **kwargs):
        super().__init__(config, **kwargs)
        self._staged_formats = {
            name: {
                "type": "json_schema",
                "json_schema": {
                    "name": f"contract_{name}",
                    "strict": True,
                    "schema": schema.json_schema(),
                },
            }
            for name, schema in self.schemas.items()
        }
        self._formats[hashlib.sha256(self.prompt().encode()).hexdigest()] = (
            self._staged_formats[self.initial_schema_stage]
        )

    def format_for(self, messages):
        return deepcopy(self._staged_formats[self.stage_from_prompt(messages)])

    def public(self):
        result = super().public()
        result["transport"].update(
            initial_prompt_protocol=self.protocol_version,
            initial_prompt_sha256=hashlib.sha256(self.prompt().encode()).hexdigest(),
            phase_schema_registry={
                name: fingerprint(native_action_options(schema.json_schema()))
                for name, schema in self.schemas.items()
            },
            transition="full original source character coverage or final budget response",
        )
        return result


def audit_stages(task, event, limits, config):
    """Recompute phase and permitted actions from source reads, not stored claims."""
    from app.verification.tools import DocumentTools

    session = DocumentTools(task, limits.tools)
    controls = [c for c in event["control_events"] if "phase" in c]
    sent_controls = []
    for message in event["transcript"]:
        if message["role"] == "user":
            payload = json.loads(message["content"], object_pairs_hook=unique_json)
            if "controller" in payload:
                sent_controls.append(payload["controller"])
    if sent_controls != controls:
        raise ValueError("stage control trace differs from sent messages")
    if [c["step"] for c in controls] != list(range(1, event["steps"] + 1)):
        raise ValueError("stage control steps differ")
    for control in controls:
        step = control["step"]
        calls = sum(a["step"] < step for a in event["attempts"])
        if (
            control["remaining_steps_including_this"] != limits.max_steps - step + 1
            or control["remaining_case_model_calls"] != limits.max_model_calls - calls
            or control["remaining_tool_calls"]
            != limits.tools.max_calls - len(session.events)
        ):
            raise ValueError("stage budgets differ")
        budget_final = (
            step == limits.max_steps
            or calls >= limits.max_model_calls - 1
            or calls >= config.max_calls - 1
            or len(session.events) >= limits.tools.max_calls
        )
        expected = select_stage(session, budget_final)
        if (
            control.get("action_stage") != expected.name
            or control["instruction"] != expected.terminal_hint
        ):
            raise ValueError("stage selection differs from original coverage")
        if control["phase"] != ("investigate" if expected.allow_tools else "final"):
            raise ValueError("stage phase differs")
        for call in event["tool_calls"]:
            if call["step"] == step:
                if not expected.allow_tools:
                    raise ValueError("tool executed in decision stage")
                session.execute(call["request"])
    return controls
