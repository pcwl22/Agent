import copy
import json

import pytest
from pydantic import ValidationError

from app.verification import bound_adjudication as v5
from app.verification.adjudication import AdjudicationConfig, execute_adjudicated
from app.verification.agent import AgentConfig
from app.verification.baseline import Budget, RunConfig
from app.verification.provider import Completion, ProviderError
from app.verification.reliable_adjudication import Delivery, execute_reliable
from app.verification.request_journal import (
    JournalBlocked,
    JournalBudget,
    JournalProvider,
    RequestJournal,
)
from eval.contract_nli.validate_reliable import validate_reliable

READ = {"kind": "tool", "request": {"operation": "read_document", "length": 8000}}


class Provider:
    def __init__(self, *actions):
        self.actions, self.prompts = list(actions), []

    def complete(self, messages, **kwargs):
        self.prompts.append(copy.deepcopy(messages))
        action = self.actions.pop(0)
        if isinstance(action, BaseException):
            raise action
        return Completion(
            json.dumps(action),
            "fake",
            "id",
            "stop",
            {"prompt_tokens": 10, "completion_tokens": 5},
        )


def answer():
    return {
        "outcome": "Entailment",
        "citations": [{"span_id": 0, "quote": "Staff may read."}],
        "reason": "Source.",
    }


def config():
    return RunConfig(concurrency=1, max_attempts=1, max_rate_limit_events=1)


def seed(task, body=None):
    cfg = config()
    provider = Provider(READ, {"kind": "decision", "answer": body or answer()})
    return v5.execute_initial(task, provider, cfg, Budget(cfg), settings=AgentConfig())


def assessment(body=None):
    return {"kind": "assessment", "proposal": body or answer()}


def judge(candidate="proposal", outcome="Entailment"):
    return {
        "kind": "adjudication",
        "candidate": candidate,
        "outcome": outcome,
        "reason": "Select source-bound candidate.",
    }


def run(task, initial, provider, mode="reviewer", budget=None):
    cfg = config()
    event = execute_reliable(
        task,
        provider,
        cfg,
        budget or Budget(cfg),
        settings=AdjudicationConfig(),
        mode=mode,
        initial=initial,
    )
    validate_reliable(task, event, initial, AgentConfig().tools)
    return event


@pytest.mark.parametrize("mode", ["self", "reviewer"])
def test_identical_valid_candidate_skips_judge_and_retains_immutable_draft(
    dataset, mode
):
    task = dataset.inputs[0]
    initial = seed(task)
    before = copy.deepcopy(initial)
    proposed = answer()
    proposed["reason"] = "Different rationale."
    provider = Provider(assessment(proposed))
    event = run(task, initial, provider, mode)
    assert initial == before
    assert len(provider.prompts) == event["model_calls"] == 1
    assert event["controller_route"] == "skipped_no_change"
    assert not event["adjudication_completed"]
    assert event["decision"] == initial["decision"]
    assert event["delivery"]["status"] == "completed"
    assert event["delivery"]["review_status"] == "consistent"
    assert event["delivery"]["source"] == "initial"
    strict_provider = Provider(assessment(proposed), judge())
    strict = execute_adjudicated(
        task,
        strict_provider,
        config(),
        Budget(config()),
        settings=AdjudicationConfig(),
        mode=mode,
        initial=initial,
        version="v5.1",
    )
    assert strict["model_calls"] == 2 and strict["adjudication_completed"]


def test_exact_quotes_reordered_without_text_normalization(dataset):
    body = answer()
    body["citations"].append({"span_id": 1, "quote": "Others may not."})
    initial = seed(dataset.inputs[0], body)
    body["citations"].reverse()
    assert (
        run(dataset.inputs[0], initial, Provider(assessment(body)))["controller_route"]
        == "skipped_no_change"
    )


def test_notmentioned_checked_list_order_is_ignored_but_changes_are_judged(dataset):
    body = {
        "outcome": "NotMentioned",
        "checked_span_ids": [0, 1],
        "reason": "No relevant clause.",
    }
    initial = seed(dataset.inputs[2], body)
    body["checked_span_ids"].reverse()
    assert (
        run(dataset.inputs[2], initial, Provider(assessment(body)))["controller_route"]
        == "skipped_no_change"
    )
    body["checked_span_ids"] = [0]
    provider = Provider(assessment(body), judge(outcome="NotMentioned"))
    event = run(dataset.inputs[2], initial, provider)
    assert len(provider.prompts) == 2 and event["controller_route"] == "adjudication"


def test_same_ids_with_different_valid_quote_still_requires_judge(dataset):
    task = dataset.inputs[0]
    initial = seed(task)
    body = answer()
    body["citations"][0]["quote"] = "Staff"
    provider = Provider(assessment(body), judge())
    event = run(task, initial, provider)
    assert event["adjudication_completed"] and len(provider.prompts) == 2


@pytest.mark.parametrize("stage", ["assessment", "adjudication"])
@pytest.mark.parametrize("code", ["TIMEOUT", "CONNECTION_ERROR"])
def test_technical_failure_preserves_strict_failure_and_provisional_initial(
    dataset, stage, code
):
    task = dataset.inputs[0]
    initial = seed(task)
    failure = ProviderError(code, retryable=True)
    body = answer()
    body["citations"][0]["quote"] = "Staff"
    provider = (
        Provider(failure)
        if stage == "assessment"
        else Provider(assessment(body), failure)
    )
    event = run(task, initial, provider)
    assert event["decision"]["status"] == "failed"
    assert event["decision"]["reason"] == code
    assert event["delivery"]["status"] == "provisional"
    assert event["delivery"]["review_status"] == "failed"
    assert event["delivery"]["selected_decision"] == initial["decision"]
    assert event["delivery"]["failure_reason"] == code
    assert not event["adjudication_completed"]


@pytest.mark.parametrize("invalid", ["quote", "extra_field"])
def test_invalid_assessment_is_not_repaired_or_skipped(dataset, invalid):
    task = dataset.inputs[0]
    initial = seed(task)
    body = answer()
    if invalid == "quote":
        body["citations"][0]["quote"] = "Never present."
    else:
        body["citations"][0]["start"] = 0
    provider = Provider(assessment(body))
    event = run(task, initial, provider)
    assert event["decision"]["status"] == "failed"
    assert event["consistency_proof"] is None and len(provider.prompts) == 1
    assert event["delivery"]["status"] == "provisional"


def test_explicit_model_review_is_not_overwritten_with_initial(dataset):
    task = dataset.inputs[0]
    initial = seed(task)
    provider = Provider(
        assessment({"outcome": "needs_review", "reason": "Unresolved."}),
        judge("review", "needs_review"),
    )
    event = run(task, initial, provider)
    assert event["decision"]["status"] == event["delivery"]["status"] == "needs_review"
    assert event["delivery"]["selected_decision"] is None
    assert event["delivery"]["failure_reason"] is None


def test_invalid_initial_cannot_be_delivered_and_needs_no_branch_calls(dataset):
    cfg = config()
    initial = v5.execute_initial(
        dataset.inputs[0],
        Provider(ProviderError("TIMEOUT", retryable=False)),
        cfg,
        Budget(cfg),
        settings=AgentConfig(),
    )
    provider = Provider()
    event = run(dataset.inputs[0], initial, provider)
    assert event["delivery"]["status"] == "failed"
    assert event["delivery"]["selected_decision"] is None
    assert event["delivery"]["review_status"] == "not_started"
    assert not provider.prompts


def test_forged_initial_quote_rejected_before_new_requests(dataset):
    task = dataset.inputs[0]
    initial = seed(task)
    initial["protocol_output"]["answer"]["citations"][0]["quote"] = "Not in source."
    initial["attempts"][-1]["content"] = json.dumps(initial["protocol_output"])
    provider = Provider()
    with pytest.raises(ValueError):
        run(task, initial, provider)
    assert not provider.prompts


def test_429_stop_remains_sticky_with_provisional_delivery(dataset):
    task = dataset.inputs[0]
    initial = seed(task)
    budget = Budget(config())
    event = run(
        task,
        initial,
        Provider(ProviderError("HTTP_429", retryable=True)),
        budget=budget,
    )
    assert budget.abort_code == "RATE_LIMIT_CIRCUIT_OPEN"
    assert event["delivery"]["status"] == "provisional"
    second = Provider()
    event = run(task, initial, second, budget=budget)
    assert event["decision"]["status"] == "failed" and not second.prompts
    assert event["delivery"]["review_status"] == "not_started"


def test_saved_consistent_response_replays_without_network(dataset, tmp_path):
    task = dataset.inputs[0]
    initial = seed(task)
    path = tmp_path / "journal.sqlite3"
    journal = RequestJournal(path, {"controller_test": "v1"})
    budget = JournalBudget(config(), journal, "self")
    budget.case(task.case_id)
    provider = Provider(assessment())
    first = run(
        task, initial, JournalProvider(provider, budget), mode="self", budget=budget
    )
    journal.close()  # Crash point: response committed; case event not yet saved.
    journal = RequestJournal(path, {"controller_test": "v1"})
    budget = JournalBudget(config(), journal, "self")
    budget.case(task.case_id)
    empty = Provider()
    second = run(
        task, initial, JournalProvider(empty, budget), mode="self", budget=budget
    )
    assert second["delivery"] == first["delivery"]
    assert budget.replayed == 1 and not empty.prompts
    assert journal.accounting()["recorded_requests"] == 1
    journal.close()


def test_unknown_inflight_is_not_retried_by_controller(dataset, tmp_path):
    task = dataset.inputs[0]
    initial = seed(task)
    journal = RequestJournal(tmp_path / "journal.sqlite3", {"controller_test": "v1"})
    budget = JournalBudget(config(), journal, "reviewer")
    budget.case(task.case_id)
    with pytest.raises(KeyboardInterrupt):
        run(
            task,
            initial,
            JournalProvider(Provider(KeyboardInterrupt()), budget),
            budget=budget,
        )
    journal.close()
    journal = RequestJournal(tmp_path / "journal.sqlite3", {"controller_test": "v1"})
    with pytest.raises(JournalBlocked, match="UNKNOWN_INFLIGHT_REQUEST"):
        journal.check_inflight()
    journal.close()


@pytest.mark.parametrize("tamper", ["proof", "delivery"])
def test_independent_audit_rejects_controller_metadata_tampering(dataset, tamper):
    task = dataset.inputs[0]
    initial = seed(task)
    event = run(task, initial, Provider(assessment()))
    if tamper == "proof":
        event["consistency_proof"]["initial_answer_sha256"] = "0" * 64
    else:
        event["delivery"]["review_status"] = "completed"
    with pytest.raises((ValueError, ValidationError)):
        validate_reliable(task, event, initial, AgentConfig().tools)


def test_delivery_contract_rejects_failure_presented_as_completed(dataset):
    task = dataset.inputs[0]
    initial = seed(task)
    event = run(task, initial, Provider(ProviderError("TIMEOUT", retryable=False)))
    event["delivery"]["status"] = "completed"
    with pytest.raises(ValidationError):
        Delivery.model_validate(event["delivery"])
