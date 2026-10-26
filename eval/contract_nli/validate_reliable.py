"""Independent source/trace validation for reliable controller branches; no gold."""

import json

from app.verification import bound_adjudication as v5
from app.verification.baseline import unique_json
from app.verification.models import VerificationDecision
from app.verification.reliable_adjudication import VERSION, Delivery
from app.verification.request_journal import fingerprint
from app.verification.tools import DocumentTools
from eval.contract_nli.analyze_adjudication import validate_branch
from eval.contract_nli.retrieval_audit import trace_coverage


def require(condition, message):
    if not condition:
        raise ValueError(message)


def normalized(answer):
    value = answer.model_dump(mode="json", exclude={"reason"})
    if "citations" in value:
        value["citations"].sort(key=lambda c: (c["span_id"], c["quote"]))
    if "checked_span_ids" in value:
        value["checked_span_ids"].sort()
    return value


def validate_reliable(task, event, initial, limits):
    require(event["controller_version"] == VERSION, "controller version differs")
    require(
        event["strategy"] in {"reliable-self", "reliable-reviewer"}, "unknown strategy"
    )
    trace_coverage(task, initial, "single-agent-tools", require_citation_view=True)
    draft = VerificationDecision.model_validate(initial["decision"])
    draft.check_input(task)
    action = None
    if draft.status == "completed":
        action = v5.InitialDecision.model_validate(initial["protocol_output"])
        require(
            bool(initial["attempts"])
            and not initial["attempts"][-1]["error_code"]
            and json.loads(
                initial["attempts"][-1]["content"], object_pairs_hook=unique_json
            )
            == action.model_dump(mode="json"),
            "initial output differs from successful raw response",
        )
        session = DocumentTools(task, limits)
        for call in initial["tool_calls"]:
            require(
                session.execute(call["request"]).model_dump(mode="json")
                == call["result"],
                "initial tool replay differs",
            )
        restored, _ = v5.finish_initial(action, task, session)
        require(restored == draft, "initial bound output differs")
    proposal = validate_branch(task, event, initial, limits, "v5.1", check_final=False)
    stages = event["stages"]
    strict = VerificationDecision.model_validate(event["decision"])
    strict.check_input(task)
    proof = event["consistency_proof"]
    if event["controller_route"] == "skipped_no_change":
        require(
            len(stages) == 1 and proposal is not None and action is not None,
            "skip lacks valid completed candidates",
        )
        require(
            stages[0]["event"]["decision"]["status"] == draft.status == "completed",
            "skip contains unresolved candidate",
        )
        require(
            normalized(action.answer) == normalized(proposal.proposal),
            "skip candidates differ",
        )
        expected = {
            "comparison": "full-answer-except-reason/order",
            "initial_answer_sha256": fingerprint(normalized(action.answer)),
            "proposal_answer_sha256": fingerprint(normalized(proposal.proposal)),
        }
        require(
            proof == expected
            and strict == draft
            and not event["adjudication_completed"],
            "skip proof or selected result differs",
        )
    else:
        require(proof is None, "unexpected consistency proof")
        require(
            not (len(stages) == 1 and proposal is not None),
            "valid assessment requires a consistent skip or an adjudication stage",
        )
        expected_route = (
            "adjudication"
            if len(stages) == 2
            else "assessment_incomplete"
            if stages
            else "not_started"
        )
        require(event["controller_route"] == expected_route, "controller route differs")
        expected = stages[-1]["event"]["decision"] if stages else initial["decision"]
        # Only the existing fatal-abort branch may override an unstarted draft.
        require(
            event["decision"] == expected
            or (
                not stages
                and strict.status == "failed"
                and strict.reason
                in {
                    "RATE_LIMIT_CIRCUIT_OPEN",
                    "RUN_DEADLINE",
                    "RUN_BUDGET_EXCEEDED",
                    "HTTP_400",
                    "HTTP_401",
                    "HTTP_402",
                    "HTTP_403",
                    "HTTP_404",
                    "HTTP_422",
                    "INITIAL_NOT_REVIEWABLE",
                }
            ),
            "strict result differs from last stage",
        )
        require(
            event["adjudication_completed"]
            == bool(
                len(stages) == 2 and stages[-1]["event"]["protocol_output"] is not None
            ),
            "adjudication status differs",
        )
    result = Delivery.model_validate(event["delivery"])
    require(
        result.initial_decision == draft and result.strict_decision == strict,
        "delivery differs from strict or initial decision",
    )
    if proof:
        expected_review = "consistent"
    elif not stages:
        expected_review = "not_started"
    elif strict.status == "completed":
        expected_review = "completed"
    elif strict.status == "failed":
        expected_review = "failed"
    else:
        expected_review = "needs_review"
    require(result.review_status == expected_review, "delivery review status differs")
    expected_status = (
        "provisional"
        if strict.status == "failed" and draft.status == "completed"
        else strict.status
    )
    require(result.status == expected_status, "delivery selection policy differs")
    return result
