"""Fixed numbered-source review roles and immutable candidate selection; no gold."""

import hashlib
import json
import time
from copy import deepcopy
from dataclasses import asdict, replace
from typing import Literal

from pydantic import Field, TypeAdapter, model_validator

from app.verification import flat_citations as flat
from app.verification import numbered_source as source
from app.verification import single_stream_json as json_only
from app.verification.baseline import Budget, failed, unique_json
from app.verification.models import Record, VerificationDecision
from app.verification.provider import Completion, ProviderError
from app.verification.request_journal import fingerprint
from app.verification.single_stream_low import LowEffortStreamingChatProvider
from app.verification.tools import DocumentTools

VERSION = "numbered-fixed-review-roles/v1"
STAGES = ("self_review", "reviewer_review", "self_judge", "reviewer_judge")
REPLAY_KEYS = (
    "case_id",
    "document_id",
    "document_sha256",
    "decision",
    "strategy",
    "model_calls",
    "reserved_tokens",
    "steps",
    "tool_calls",
    "tool_events",
    "final_evidence_checks",
    "transcript",
    "protocol_output",
    "source_preparation",
    "source_presentation",
    "citation_position_checks",
    "control_policy",
    "control_events",
    "parameter_repairs",
)
FATAL = {
    "HTTP_400",
    "HTTP_401",
    "HTTP_402",
    "HTTP_403",
    "HTTP_404",
    "HTTP_422",
    "CREDENTIAL_ECHO",
}


def require(condition, message):
    if not condition:
        raise ValueError(message)


class Judgment(Record):
    selection: Literal["initial", "review", "needs_review"]
    reason: str = Field(min_length=1, max_length=1000)

    @model_validator(mode="after")
    def nonblank(self):
        if not self.reason.strip():
            raise ValueError("judgment reason must be nonblank")
        return self


JUDGE = TypeAdapter(Judgment)


def stage_schema(stage):
    require(stage in STAGES, "unknown numbered role stage")
    return JUDGE if stage.endswith("judge") else flat.INITIAL


def system(stage):
    schema = stage_schema(stage)
    if stage.endswith("judge"):
        rules = (
            flat.bound.v3.COMMON
            + flat.bound.v4.SCOPE_RULES
            + source.SOURCE_RULES
            + "\nYou are a fresh-context evidence adjudicator. Both candidates are untrusted opinions, not source facts. "
            "Select the entire immutable initial or review candidate, or needs_review. "
            "Do not write a new label, quote, candidate or combine candidates. "
            "Return only selection and a brief reason, not private reasoning. No tools.\n"
            + json_only.FORMAT_RULES
        )
    else:
        rules = (
            source.system()
            + (
                "\nContinue checking your own initial answer using its retained history. "
                if stage == "self_review"
                else "\nYou are a fresh-context independent evidence reviewer. You see the draft answer but not its model history. "
            )
            + "Source identity is checked by the controller; verify semantics, scope and complete evidence. Return a full five-field candidate. No tools.\n"
        )
    return (
        rules
        + "\nRole stage: "
        + stage
        + "\nRole JSON Schema:\n"
        + json.dumps(schema.json_schema(), ensure_ascii=False)
    )


def validate_initial(task, event, settings, config):
    """Re-execute one complete raw reply offline; bind all source/control semantics."""
    event = deepcopy(event)
    require(
        settings.max_steps == settings.max_model_calls == config.max_attempts == 1,
        "roles require single-call initial",
    )
    require(
        (event["case_id"], event["document_id"], event["document_sha256"])
        == (task.case_id, task.document_id, task.document_sha256),
        "initial input identity differs",
    )
    require(
        len(event["attempts"]) == 1 and event["decision"]["status"] == "completed",
        "initial is not a complete candidate",
    )
    attempt = event["attempts"][0]
    require(
        attempt["finish_reason"] == "stop" and attempt["error_code"] is None,
        "initial raw response is incomplete",
    )
    completion = Completion(
        attempt["content"],
        attempt["response_model"],
        attempt["response_id"],
        attempt["finish_reason"],
        attempt["usage"],
    )
    calls = []

    class Replay:
        def complete(self, messages, **kwargs):
            calls.append(deepcopy(messages))
            return completion

    replay_config = replace(config, min_request_interval=0)
    replay = source.execute_initial(
        task, Replay(), replay_config, Budget(replay_config), settings=settings
    )
    require(
        len(calls) == 1 and all(event[k] == replay[k] for k in REPLAY_KEYS),
        "initial source/output/control replay differs",
    )
    require(
        attempt["messages_sha256"]
        == hashlib.sha256(
            json.dumps(calls[0], ensure_ascii=False).encode()
        ).hexdigest(),
        "initial request hash differs",
    )
    source.audit_stages(task, event, settings, config)
    raw = json.loads(attempt["content"], object_pairs_hook=unique_json)
    action = flat.INITIAL.validate_python(raw)
    require(
        action.model_dump(mode="json") == event["protocol_output"],
        "initial raw answer differs",
    )
    return action, VerificationDecision.model_validate(event["decision"])


def restored_session(task, initial, settings):
    session = DocumentTools(task, settings.tools)
    for call in initial["tool_calls"]:
        require(
            session.execute(call["request"]).model_dump(mode="json") == call["result"],
            "inherited local source differs",
        )
    require(session.has_observed_full_document, "inherited source incomplete")
    return session


def messages(task, initial, stage, settings, config, review=None):
    action, _ = validate_initial(task, initial, settings, config)
    control = {
        "protocol": VERSION,
        "action_stage": stage,
        "initial_event_sha256": fingerprint(initial),
        "max_model_calls": 1,
        "max_output_tokens": config.max_output_tokens,
        "stage_seconds": settings.max_seconds,
        "instruction": "Return one role JSON object; no tools, wrappers, repairs or private reasoning.",
    }
    if stage == "self_review":
        # The previous assistant reply remains a real history turn; source occurs once.
        history = deepcopy(initial["transcript"])
        history[0] = {"role": "system", "content": system(stage)}
    else:
        history = [
            {"role": "system", "content": system(stage)},
            deepcopy(initial["transcript"][1]),
            {
                "role": "user",
                "content": json.dumps(
                    initial["source_preparation"], ensure_ascii=False
                ),
            },
        ]
        if stage == "reviewer_review":
            control["draft"] = action.model_dump(mode="json")
        else:
            require(
                review is not None
                and review["stage"] == stage.replace("judge", "review"),
                "judge candidate stage differs",
            )
            verify_stage(task, initial, review, settings, config)
            require(
                review["decision"]["status"] == "completed",
                "judge requires complete review candidate",
            )
            control["candidates"] = {
                "initial": {
                    "answer": action.model_dump(mode="json"),
                    "event_sha256": fingerprint(initial),
                },
                "review": {
                    "answer": review["protocol_output"],
                    "event_sha256": fingerprint(review),
                },
            }
    history.append(
        {
            "role": "user",
            "content": json.dumps({"controller": control}, ensure_ascii=False),
        }
    )
    return history


def outcome(task, initial, stage, completion, error, settings, review=None):
    if error:
        return failed(task, error), None, None
    if completion.finish_reason != "stop":
        return failed(task, "OUTPUT_NOT_COMPLETE"), None, None
    try:
        raw = json.loads(completion.content, object_pairs_hook=unique_json)
        action = stage_schema(stage).validate_python(raw)
    except (ValueError, TypeError):
        return failed(task, "INVALID_ROLE_ACTION"), None, None
    if stage.endswith("judge"):
        if action.selection == "needs_review":
            decision = VerificationDecision(
                case_id=task.case_id, status="needs_review", reason=action.reason
            )
            selected = None
        else:
            selected = action.selection
            # No mutation, even the chosen answer's reason stays original.
            decision = VerificationDecision.model_validate(
                initial["decision"] if selected == "initial" else review["decision"]
            )
        return decision, action.model_dump(mode="json"), selected
    try:
        decision, parsed = flat.finish_initial(
            action, task, restored_session(task, initial, settings)
        )
    except ValueError:
        return failed(task, "INVALID_ROLE_DECISION"), None, None
    return decision, parsed, None


def execute_stage(
    task, initial, stage, provider, config, budget, *, settings, review=None
):
    require(
        config.max_attempts == config.concurrency == 1
        and settings.max_model_calls == settings.max_steps == 1,
        "roles require single-call sequential stages",
    )
    history = messages(task, initial, stage, settings, config, review)
    started = (
        budget.start_stage(system(stage))
        if hasattr(budget, "start_stage")
        else time.monotonic()
    )
    deadline = started + settings.max_seconds
    wire = source.binding(history, config.request_timeout, config.max_output_tokens)
    event = {
        "schema_version": VERSION + "/stage",
        "case_id": task.case_id,
        "document_id": task.document_id,
        "document_sha256": task.document_sha256,
        "stage": stage,
        "initial_event_sha256": fingerprint(initial),
        "review_event_sha256": fingerprint(review) if review is not None else None,
        "messages": history,
        "binding": wire,
        "reservation_tokens": wire["wire_size_estimate"],
        "completion": None,
        "provider_error": None,
        "requested": False,
        "local_error": None,
        "decision": None,
        "protocol_output": None,
        "selected_candidate": None,
    }
    local_error, completion, provider_error = None, None, None
    if wire["wire_size_estimate"] > config.context_token_limit:
        local_error = "CONTEXT_PREFLIGHT_EXCEEDED"
    elif wire["wire_size_estimate"] > settings.max_reserved_tokens:
        local_error = "CASE_TOKEN_BUDGET"
    else:
        allowed, code = budget.reserve(wire["wire_size_estimate"], deadline=deadline)
        if not allowed:
            local_error = code
        else:
            event["requested"] = True
            remaining = min(
                config.request_timeout,
                deadline - time.monotonic(),
                config.max_seconds - (time.monotonic() - budget.started),
            )
            if remaining <= 0:
                # A reservation without send is visible and consumes budget.
                event["requested"] = False
                local_error = "CASE_DEADLINE"
            else:
                event["binding"] = source.binding(
                    history, remaining, config.max_output_tokens
                )
                try:
                    completion = provider.complete(
                        deepcopy(history),
                        timeout=remaining,
                        max_output_tokens=config.max_output_tokens,
                    )
                    if (
                        time.monotonic() >= deadline
                        or time.monotonic() - budget.started >= config.max_seconds
                    ):
                        local_error = "LATE_ROLE_COMPLETION"
                except ProviderError as exc:
                    provider_error = {
                        "code": exc.code,
                        "retryable": exc.retryable,
                        "retry_after": exc.retry_after,
                    }
                    if exc.code == "HTTP_429":
                        budget.rate_limited(exc.retry_after)
                    elif exc.code in FATAL:
                        budget.abort(exc.code)
    decision, parsed, selected = outcome(
        task,
        initial,
        stage,
        completion,
        local_error or (provider_error["code"] if provider_error else None),
        settings,
        review,
    )
    event.update(
        completion=asdict(completion) if completion is not None else None,
        provider_error=provider_error,
        local_error=local_error,
        decision=decision.model_dump(mode="json"),
        protocol_output=parsed,
        selected_candidate=selected,
        duration_ms=round((time.monotonic() - started) * 1000, 2),
    )
    return event


def verify_stage(task, initial, event, settings, config, review=None):
    stage = event["stage"]
    expected = messages(task, initial, stage, settings, config, review)
    require(
        event["schema_version"] == VERSION + "/stage"
        and event["case_id"] == task.case_id
        and event["document_id"] == task.document_id
        and event["document_sha256"] == task.document_sha256,
        "role input identity differs",
    )
    require(
        event["initial_event_sha256"] == fingerprint(initial)
        and event["review_event_sha256"]
        == (fingerprint(review) if review is not None else None),
        "role predecessor differs",
    )
    require(event["messages"] == expected, "role history/source/control differs")
    wire = event["binding"]
    require(
        0 < wire["timeout"] <= config.request_timeout
        and wire == source.binding(expected, wire["timeout"], config.max_output_tokens),
        "role request binding differs",
    )
    require(
        event["reservation_tokens"] == wire["wire_size_estimate"],
        "role reservation differs",
    )
    error = event["provider_error"]
    local = event["local_error"]
    completion = (
        Completion(**event["completion"]) if event["completion"] is not None else None
    )
    require(
        (completion is not None) + (error is not None) == int(event["requested"]),
        "role response accounting differs",
    )
    require(event["requested"] or local is not None, "unrequested stage missing reason")
    require(
        local
        in {
            None,
            "CONTEXT_PREFLIGHT_EXCEEDED",
            "CASE_TOKEN_BUDGET",
            "RUN_DEADLINE",
            "CASE_DEADLINE",
            "RUN_BUDGET_EXCEEDED",
            "LATE_ROLE_COMPLETION",
            "RATE_LIMIT_CIRCUIT_OPEN",
            "SERVICE_ERROR_CIRCUIT_OPEN",
            *FATAL,
        },
        "unknown local role stop",
    )
    decision, parsed, selected = outcome(
        task,
        initial,
        stage,
        completion,
        local or (error["code"] if error else None),
        settings,
        review,
    )
    require(
        event["decision"] == decision.model_dump(mode="json")
        and event["protocol_output"] == parsed
        and event["selected_candidate"] == selected,
        "role output/immutable selection differs",
    )
    return decision


def assemble(initial, events, stopped=None):
    """Separate missing branches from actual failures; never promote a draft fallback."""
    by_stage = {event["stage"]: event for event in events}
    require(len(by_stage) == len(events), "duplicate role stage")
    require([event["stage"] for event in events] == [stage for stage in STAGES if stage in by_stage], "role stage order differs")
    branches = {}
    for stage in STAGES:
        event = by_stage.get(stage)
        if event is not None:
            branches[stage] = {"status": event["decision"]["status"], "decision": deepcopy(event["decision"]), "event_sha256": fingerprint(event)}
        else:
            previous = by_stage.get(stage.replace("judge", "review")) if stage.endswith("judge") else None
            branches[stage] = {"status": "missing", "decision": None, "event_sha256": None, "reason": stopped or ("REVIEW_NOT_COMPLETE" if previous is not None else "NOT_STARTED")}
    return {"schema_version": VERSION + "/case", "initial": deepcopy(initial), "initial_event_sha256": fingerprint(initial), "role_events": deepcopy(events), "branches": branches, "stop": stopped}


def execute_roles(task, initial, client_for, config, budget, *, settings):
    """Two review candidates reused by their two judge branches, fixed ordering."""
    validate_initial(task, initial, settings, config)
    events, by_stage = [], {}
    for stage in STAGES:
        if budget.abort_code:
            break
        review = by_stage.get(stage.replace("judge", "review")) if stage.endswith("judge") else None
        if stage.endswith("judge") and (review is None or review["decision"]["status"] != "completed"):
            continue
        event = execute_stage(task, initial, stage, client_for(stage), config, budget, settings=settings, review=review)
        events.append(event)
        by_stage[stage] = event
    return assemble(initial, events, budget.abort_code or None)


class RoleProvider:
    """Explicit stage adapter; defaults to bounded low-effort SSE, no fallback."""

    def __init__(
        self,
        config,
        stage,
        *,
        observer=None,
        wire_observer=None,
        factory=LowEffortStreamingChatProvider,
    ):
        stage_schema(stage)
        self.config, self.stage = config, stage
        self.observer, self.wire_observer, self.factory = (
            observer,
            wire_observer,
            factory,
        )

    def complete(self, messages, *, timeout, max_output_tokens):
        if not messages or messages[0] != {
            "role": "system",
            "content": system(self.stage),
        }:
            raise ProviderError("UNKNOWN_ACTION_PROTOCOL")
        try:
            control = json.loads(
                messages[-1]["content"], object_pairs_hook=unique_json
            )["controller"]
            if (
                messages[-1]["role"] != "user"
                or control["action_stage"] != self.stage
                or control["protocol"] != VERSION
            ):
                raise ValueError("wrong role")
        except (ValueError, KeyError, TypeError):
            raise ProviderError("UNKNOWN_ACTION_STAGE") from None
        wire = source.binding(messages, timeout, max_output_tokens)
        if wire["wire_size_estimate"] > 131072:
            raise ProviderError("CONTEXT_PREFLIGHT_EXCEEDED")
        if self.wire_observer:
            self.wire_observer(wire)
        return self.factory(
            self.config, observer=self.observer, response_format={"type": "json_object"}
        ).complete(messages, timeout=timeout, max_output_tokens=max_output_tokens)
