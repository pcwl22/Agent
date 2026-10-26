"""Opt-in controller: preserve strict failures, deliver provisional drafts, skip no-ops."""

from __future__ import annotations

import copy
import hashlib
import json
import time
from functools import partial
from typing import Literal

from pydantic import Field, model_validator

from app.verification import bound_adjudication as v5
from app.verification import citation_output_adjudication as protocol
from app.verification.adjudication import adjudication_profile, event_hash
from app.verification.agent import AgentContinuation, AgentProtocol, execute_agent
from app.verification.baseline import unique_json
from app.verification.models import Record, VerificationDecision
from app.verification.request_journal import fingerprint
from app.verification.review import reviewable
from app.verification.tools import DocumentTools

VERSION = "reliable-controller/v1"


class Delivery(Record):
    schema_version: Literal["verification-delivery/v1"] = "verification-delivery/v1"
    status: Literal["completed", "provisional", "needs_review", "failed"]
    review_status: Literal[
        "completed", "consistent", "failed", "needs_review", "not_started"
    ]
    source: Literal["initial", "review", "none"]
    initial_decision: VerificationDecision
    strict_decision: VerificationDecision
    selected_decision: VerificationDecision | None = None
    failure_reason: str | None = Field(default=None, max_length=2000)

    @model_validator(mode="after")
    def coherent(self):
        if self.initial_decision.case_id != self.strict_decision.case_id:
            raise ValueError("delivery crosses cases")
        if self.status == "provisional":
            if (
                self.source != "initial"
                or self.initial_decision.status != "completed"
                or self.strict_decision.status != "failed"
                or self.selected_decision != self.initial_decision
                or self.review_status not in {"failed", "not_started"}
            ):
                raise ValueError(
                    "provisional requires an immutable valid draft and failed strict result"
                )
        elif self.status == "completed":
            if (
                self.strict_decision.status != "completed"
                or self.selected_decision != self.strict_decision
            ):
                raise ValueError("completed delivery must select strict result")
            if (self.review_status, self.source) not in {
                ("completed", "review"),
                ("consistent", "initial"),
            }:
                raise ValueError(
                    "completed delivery lacks completed or consistent review"
                )
            if (
                self.source == "initial"
                and self.selected_decision != self.initial_decision
            ):
                raise ValueError("consistent delivery changed draft")
        else:
            if (
                self.selected_decision is not None
                or self.source != "none"
                or self.strict_decision.status == "completed"
            ):
                raise ValueError(
                    "unresolved delivery must not contain a selected verdict"
                )
            expected = (
                "failed" if self.strict_decision.status == "failed" else "needs_review"
            )
            if self.status != expected:
                raise ValueError("delivery status differs from strict result")
            permitted = (
                {"failed", "not_started"}
                if expected == "failed"
                else {"needs_review", "not_started"}
            )
            if self.review_status not in permitted:
                raise ValueError("unresolved delivery misstates review")
        expected_reason = (
            self.strict_decision.reason
            if self.strict_decision.status == "failed"
            else None
        )
        if self.failure_reason != expected_reason:
            raise ValueError("failure details differ from strict result")
        return self


def answer_core(answer):
    """Accept only already validated proposal objects; never normalize quote text."""
    result = answer.model_dump(mode="json")
    result.pop("reason", None)
    if "citations" in result:
        result["citations"] = sorted(
            result["citations"], key=lambda c: (c["span_id"], c["quote"])
        )
    if "checked_span_ids" in result:
        result["checked_span_ids"] = sorted(result["checked_span_ids"])
    return result


def validate_initial(task, event, limits):
    decision = VerificationDecision.model_validate(event["decision"])
    decision.check_input(task)
    if (event["case_id"], event["document_id"], event["document_sha256"]) != (
        task.case_id,
        task.document_id,
        task.document_sha256,
    ):
        raise ValueError("initial source identity differs")
    if decision.status != "completed":
        return decision, None
    action = v5.InitialDecision.model_validate(event["protocol_output"])
    if not event["attempts"] or event["attempts"][-1]["error_code"]:
        raise ValueError("initial lacks successful raw response")
    raw = json.loads(event["attempts"][-1]["content"], object_pairs_hook=unique_json)
    if raw != action.model_dump(mode="json"):
        raise ValueError("initial output differs from raw response")
    session = DocumentTools(task, limits)
    for call in event["tool_calls"]:
        if session.execute(call["request"]).model_dump(mode="json") != call["result"]:
            raise ValueError("initial tool replay differs")
    restored, _ = v5.finish_initial(action, task, session)
    if restored != decision:
        raise ValueError("initial decision differs from validated bound answer")
    return decision, action.answer


def delivery(initial, strict, *, consistent, attempted):
    if strict.status == "completed":
        status, source, selected = (
            "completed",
            "initial" if consistent else "review",
            strict,
        )
        review_status = "consistent" if consistent else "completed"
    elif strict.status == "failed":
        status = "provisional" if initial.status == "completed" else "failed"
        source, selected = (
            ("initial", initial) if status == "provisional" else ("none", None)
        )
        review_status = "failed" if attempted else "not_started"
    else:
        status, source, selected = "needs_review", "none", None
        review_status = "needs_review" if attempted else "not_started"
    return Delivery(
        status=status,
        review_status=review_status,
        source=source,
        initial_decision=initial,
        strict_decision=strict,
        selected_decision=selected,
        failure_reason=strict.reason if strict.status == "failed" else None,
    )


def reliable_profile(mode, settings, initial_profile):
    base = adjudication_profile(mode, settings, "v5.1", initial_profile)
    policy = {
        "controller": VERSION,
        "model_profile": base,
        "comparison": "validated full answer; ignore reason and list order only",
        "delivery": "strict failure immutable; valid initial may be provisional; explicit review remains unresolved",
    }
    return {
        "name": f"reliable-{mode}",
        "prompt_version": VERSION,
        "prompt_sha256": hashlib.sha256(
            json.dumps(policy, sort_keys=True, ensure_ascii=False).encode()
        ).hexdigest(),
        "settings": {"mode": mode, **settings.model_dump(), "policy": policy},
    }


def execute_reliable(task, provider, config, budget, *, settings, mode, initial):
    if mode not in {"self", "reviewer"}:
        raise ValueError("invalid review mode")
    initial = copy.deepcopy(initial)
    started = time.monotonic()
    draft, original_answer = validate_initial(task, initial, settings.initial.tools)
    last, stages, proof = initial, [], None
    route = "not_started"
    if reviewable(initial) and not budget.abort_code:
        assessment = execute_agent(
            task,
            provider,
            config,
            budget,
            settings=settings.assessment,
            policy="v4",
            continuation=AgentContinuation(
                initial, protocol.ASSESS_INSTRUCTION, mode == "self"
            ),
            protocol=AgentProtocol(
                protocol.role_system("assessment", mode),
                protocol.ASSESSMENT,
                protocol.ASSESS_HINT,
                partial(protocol.finish_assessment, initial=draft),
                citation_view=True,
            ),
        )
        stages.append({"role": "assessment", "event": assessment})
        last, route = assessment, "assessment_incomplete"
        if assessment.get("protocol_output") is not None and not budget.abort_code:
            candidate = protocol.Assessment.model_validate(
                assessment["protocol_output"]
            )
            if (
                draft.status == "completed"
                and assessment["decision"]["status"] == "completed"
                and original_answer is not None
                and answer_core(original_answer) == answer_core(candidate.proposal)
            ):
                core = answer_core(original_answer)
                proof = {
                    "comparison": "full-answer-except-reason/order",
                    "initial_answer_sha256": fingerprint(core),
                    "proposal_answer_sha256": fingerprint(
                        answer_core(candidate.proposal)
                    ),
                }
                route = "skipped_no_change"
            else:
                judgment = execute_agent(
                    task,
                    provider,
                    config,
                    budget,
                    settings=settings.adjudication,
                    policy="v4",
                    continuation=AgentContinuation(
                        assessment,
                        protocol.JUDGE_INSTRUCTION,
                        mode == "self",
                        protocol.judgment_context(draft, candidate),
                    ),
                    protocol=AgentProtocol(
                        protocol.role_system("adjudication", mode),
                        protocol.ADJUDICATION,
                        protocol.JUDGE_HINT,
                        partial(
                            protocol.finish_adjudication,
                            initial=draft,
                            assessment=candidate,
                        ),
                        citation_view=True,
                    ),
                )
                stages.append({"role": "adjudication", "event": judgment})
                last, route = judgment, "adjudication"
    strict = draft if proof else VerificationDecision.model_validate(last["decision"])
    if not stages and budget.abort_code:
        strict = VerificationDecision(
            case_id=task.case_id, status="failed", reason=budget.abort_code
        )
    # A non-reviewable completed draft is not a completed review.
    if not stages and strict.status == "completed":
        strict = VerificationDecision(
            case_id=task.case_id, status="failed", reason="INITIAL_NOT_REVIEWABLE"
        )
    history = next(
        (s["event"]["transcript"] for s in reversed(stages) if s["event"]["attempts"]),
        last["transcript"],
    )
    return {
        **last,
        "decision": strict.model_dump(mode="json"),
        "duration_ms": round((time.monotonic() - started) * 1000, 2),
        "strategy": f"reliable-{mode}",
        "controller_version": VERSION,
        "controller_route": route,
        "consistency_proof": proof,
        "delivery": delivery(
            draft, strict, consistent=proof is not None, attempted=bool(stages)
        ).model_dump(mode="json"),
        "attempts": [a for s in stages for a in s["event"]["attempts"]],
        "transcript": history,
        **{
            k: sum(s["event"][k] for s in stages)
            for k in ("model_calls", "reserved_tokens", "steps", "parameter_repairs")
        },
        "initial_decision": initial["decision"],
        "initial_event_sha256": event_hash(initial),
        "reused_initial_model_calls": initial["model_calls"],
        "stages": stages,
        "adjudication_completed": bool(
            len(stages) == 2 and last.get("protocol_output") is not None
        ),
    }
