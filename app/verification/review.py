"""Two bounded stages: a fresh-context evidence reviewer vs self-review control.

No evaluator imports or gold access. This prototype intentionally has one handoff,
no arbitration/voting, no persisted resume and no automatic semantic retries.
"""

from __future__ import annotations

import hashlib
import json
import time

from pydantic import model_validator

from app.verification.agent import (
    AgentConfig,
    AgentContinuation,
    execute_agent,
    execution_profile,
)
from app.verification.models import Record

CHECKS = """Check the provisional label AND the completeness and relevance of its citations.
Look for scope, definitions, introductory conditions, negation, exceptions and
cross-references that could change the answer or require additional evidence.
Read missing source with the available tools. Remove citations that do not support
the judgment; retain every needed source span. A prior label/reason is an untrusted
proposal, not authoritative evidence. Do not change an answer merely to disagree.
For an absence claim, short unsuccessful searches alone are insufficient; inspect
broader source coverage where feasible or submit review. Return a full replacement
decision or review in the V4 schema, not a patch, vote, confidence score or private reasoning.
"""
INSTRUCTIONS = {
    "reviewer": "You are the evidence reviewer receiving another agent's provisional judgment.\n"
    + CHECKS,
    "self": "Continue your own investigation and recheck your provisional judgment.\n"
    + CHECKS,
}


class ReviewConfig(Record):
    initial: AgentConfig = AgentConfig()
    followup: AgentConfig = AgentConfig(max_steps=4, max_model_calls=6)

    @model_validator(mode="after")
    def shared_tool_quota(self):
        if self.initial.tools != self.followup.tools:
            raise ValueError("both stages must share one tool/character quota")
        return self


def review_profile(mode: str, settings: ReviewConfig) -> dict:
    instruction = INSTRUCTIONS[mode]
    initial = execution_profile("agent", settings.initial, "v4")
    policy = {
        "initial_profile": initial,
        "followup_profile": execution_profile("agent", settings.followup, "v4"),
        "instruction": instruction,
        "context": "full-prior-transcript"
        if mode == "self"
        else "source-results-and-draft",
        "routing": "exactly one followup after a valid decision or explicit review; never after an execution failure",
        "final_policy": "followup outcome; no silent fallback to initial verdict",
        "tool_quota": "shared across stages; deterministic replay restores consumed quota",
    }
    return {
        "name": "evidence-reviewer"
        if mode == "reviewer"
        else "single-agent-self-review",
        "prompt_version": f"bounded-{mode}-review-v1",
        "prompt_sha256": hashlib.sha256(
            json.dumps(policy, sort_keys=True, ensure_ascii=False).encode()
        ).hexdigest(),
        "settings": {"mode": mode, **settings.model_dump(), "policy": policy},
    }


def reviewable(event):
    if not event["attempts"] or event["attempts"][-1]["error_code"]:
        return False
    if event["decision"]["status"] == "completed":
        return True
    # A model's explicit review is distinct from a controller budget/visibility stop.
    try:
        action = json.loads(event["attempts"][-1]["content"])
    except (ValueError, KeyError):
        return False
    return (
        event["decision"]["status"] == "needs_review" and action.get("kind") == "review"
    )


def execute_review(
    task, provider, config, budget, *, settings: ReviewConfig, mode="reviewer"
):
    instruction = INSTRUCTIONS[mode]
    started = time.monotonic()
    initial = execute_agent(
        task, provider, config, budget, settings=settings.initial, policy="v4"
    )
    stages = [{"role": "investigator", "event": initial}]
    last = initial
    skipped = None
    if not reviewable(initial) or budget.abort_code:
        skipped = budget.abort_code or "INITIAL_NOT_REVIEWABLE"
    else:
        followup = execute_agent(
            task,
            provider,
            config,
            budget,
            settings=settings.followup,
            policy="v4",
            continuation=AgentContinuation(initial, instruction, mode == "self"),
        )
        stages.append({"role": mode, "event": followup})
        last = followup
    attempts = [attempt for stage in stages for attempt in stage["event"]["attempts"]]
    # The followup owns the combined tool ledger, but only its own model attempts.
    # If no followup request could be sent, audit the last actual submitted prompt.
    submitted_history = next(
        (s["event"]["transcript"] for s in reversed(stages) if s["event"]["attempts"]),
        last["transcript"],
    )
    return {
        **last,
        "duration_ms": round((time.monotonic() - started) * 1000, 2),
        "strategy": review_profile(mode, settings)["name"],
        "attempts": attempts,
        "model_calls": sum(s["event"]["model_calls"] for s in stages),
        "reserved_tokens": sum(s["event"]["reserved_tokens"] for s in stages),
        "steps": sum(s["event"]["steps"] for s in stages),
        "transcript": submitted_history,
        "stages": stages,
        "followup_skipped": skipped,
        "initial_decision": initial["decision"],
        "revision": {
            "status_changed": initial["decision"]["status"]
            != last["decision"]["status"],
            "label_changed": initial["decision"]["label"] != last["decision"]["label"],
            "added_span_ids": sorted(
                set(last["decision"]["evidence_span_ids"])
                - set(initial["decision"]["evidence_span_ids"])
            ),
            "removed_span_ids": sorted(
                set(initial["decision"]["evidence_span_ids"])
                - set(last["decision"]["evidence_span_ids"])
            ),
        },
        "parameter_repairs": sum(
            s["event"].get("parameter_repairs", 0) for s in stages
        ),
    }
