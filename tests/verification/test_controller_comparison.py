import json
import sqlite3

import pytest
from test_durable_analysis import Provider

from verification.adjudication import AdjudicationConfig
from verification.agent import AgentConfig
from verification.baseline import RunConfig
from verification.controller_comparison import DEFAULT_ORDER
from verification.durable_runner import run_durable
from verification.provider import ProviderError
from verification.request_journal import JournalBlocked, RequestJournal
from eval.contract_nli.analyze_durable import analyze_durable
from eval.contract_nli.prepare import write_split



def _wide_budget_settings() -> AdjudicationConfig:
    """CI machines can spend longer than the default stage budget between the
    original run and its resume; the assertion under test is accounting, not
    wall-clock speed, so give every stage a wide deadline."""
    return AdjudicationConfig(
        initial=AgentConfig(max_seconds=3600),
        assessment=AgentConfig(max_steps=4, max_model_calls=6, max_seconds=3600),
        adjudication=AgentConfig(
            max_steps=1, max_model_calls=2, max_reserved_tokens=200000, max_seconds=3600
        ),
    )

@pytest.fixture
def experiment(dataset, tmp_path):
    write_split(tmp_path, "data", dataset)
    return tmp_path / "data", tmp_path / "run", tmp_path / "analysis"


def run(paths, provider, *, resume=False, case_ids=None, order=DEFAULT_ORDER):
    return run_durable(
        paths[0] / "inputs.jsonl",
        paths[1],
        provider=provider,
        public_provider={},
        config=RunConfig(concurrency=1, max_attempts=1, max_rate_limit_events=1),
        settings=_wide_budget_settings(),
        document_ids=("1",),
        resume=resume,
        controller="compare",
        comparison_order=order,
        case_ids=case_ids,
    )


def test_shared_initial_five_arms_and_separate_policy_role_scores(experiment):
    provider = Provider()
    assert run(experiment, provider)["status"] == "finished"
    report = analyze_durable(*experiment)
    assert report["paired_comparison_complete"] and report["order"] == list(
        DEFAULT_ORDER
    )
    assert provider.calls == report["accounting"]["recorded_requests"] == 24
    assert report["requests_linked_to_terminal_traces"] == 24
    for mode in ("self", "reviewer"):
        contrast = report["policy_comparisons"][mode]
        assert contrast["branch_request_delta"] == -3
        assert contrast["accuracy_delta"] == contrast["joint_exact_accuracy_delta"] == 0
        assert (
            report["results"]["reliable_" + mode]["delivery_metrics"][
                "consistent_skips"
            ]
            == 3
        )
    assert set(report["role_comparisons"]) == {"strict", "reliable"}
    with sqlite3.connect(experiment[1] / "journal.sqlite3") as db:
        refs = [
            json.loads(e)["initial_event_sha256"]
            for (e,) in db.execute(
                "SELECT event FROM cases WHERE case_id='contractnli:1:h1' AND arm!='initial'"
            )
        ]
    assert len(refs) == 4 and len(set(refs)) == 1


def test_subset_keeps_whole_source_and_full_selected_denominator(experiment):
    provider = Provider()
    run(experiment, provider, case_ids=("contractnli:1:h1", "contractnli:1:h3"))
    report = analyze_durable(*experiment)
    assert report["unique_cases"] == 2 and provider.calls == 16
    assert all(r["metrics"]["cases"] == 2 for r in report["results"].values())
    with sqlite3.connect(experiment[1] / "journal.sqlite3") as db:
        events = [
            json.loads(e)
            for (e,) in db.execute("SELECT event FROM cases WHERE arm='initial'")
        ]
    assert all(
        "Staff may read. Others may not." in json.dumps(e["tool_calls"]) for e in events
    )


@pytest.mark.parametrize(
    "ids",
    [
        [],
        ["contractnli:1:h1"] * 2,
        ["missing"],
        ["contractnli:1:h3", "contractnli:1:h1"],
    ],
)
def test_invalid_subset_rejected_before_any_request(experiment, ids):
    provider = Provider()
    with pytest.raises(ValueError):
        run(experiment, provider, case_ids=ids)
    assert provider.calls == 0 and not experiment[1].exists()


class Errors(Provider):
    def __init__(self, failures):
        super().__init__()
        self.failures = failures

    def complete(self, messages, **kwargs):
        code = self.failures.get(self.calls + 1)
        if code:
            self.calls += 1
            raise ProviderError(code, retryable=False)
        return super().complete(messages, **kwargs)


@pytest.mark.parametrize(
    "codes",
    [
        ("TIMEOUT", "HTTP_500", "CONNECTION_ERROR"),
        ("HTTP_503", "INVALID_PROVIDER_RESPONSE", "TIMEOUT"),
    ],
)
def test_mixed_service_errors_stop_before_fourth_request_and_stay_stopped(
    experiment, codes
):
    provider = Errors(dict(enumerate(codes, 1)))
    record = run(experiment, provider)
    assert (
        record["status"] == "stopped"
        and record["reason"] == "SERVICE_ERROR_CIRCUIT_OPEN"
    )
    report = analyze_durable(*experiment)
    assert provider.calls == report["accounting"]["recorded_requests"] == 3
    assert report["policy_comparisons"] == {} and report["scored_arms"] == []
    assert run(experiment, provider, resume=True)["status"] == "stopped"
    assert provider.calls == 3


def test_service_window_crosses_arm_boundary(experiment):
    provider = Errors({6: "TIMEOUT", 7: "CONNECTION_ERROR", 8: "HTTP_502"})
    run(experiment, provider)
    report = analyze_durable(*experiment)
    assert provider.calls == 8
    assert report["results"]["initial"]["metrics"] is not None
    assert report["results"]["strict_self"]["metrics"] is None
    assert not report["paired_comparison_complete"]


def test_service_circuit_and_error_receipt_commit_atomically(experiment, monkeypatch):
    original = RequestJournal.save_event

    def crash(journal, arm, case_id, event):
        if journal.db.execute("SELECT abort FROM arms WHERE abort!=''").fetchone():
            raise KeyboardInterrupt
        return original(journal, arm, case_id, event)

    monkeypatch.setattr(RequestJournal, "save_event", crash)
    provider = Errors({1: "TIMEOUT", 2: "HTTP_500", 3: "CONNECTION_ERROR"})
    with pytest.raises(KeyboardInterrupt):
        run(experiment, provider)
    monkeypatch.setattr(RequestJournal, "save_event", original)
    assert run(experiment, provider, resume=True)["status"] == "stopped"
    report = analyze_durable(*experiment)
    assert (
        provider.calls == 3
        and report["receipt_only_requests_without_terminal_trace"] == 1
    )


def test_saved_assessment_replay_does_not_double_count_service_window(
    experiment, monkeypatch
):
    original = RequestJournal.save_event

    def crash(journal, arm, case_id, event):
        if arm == "reliable_self":
            raise KeyboardInterrupt
        return original(journal, arm, case_id, event)

    monkeypatch.setattr(RequestJournal, "save_event", crash)
    provider = Provider()
    with pytest.raises(KeyboardInterrupt):
        run(experiment, provider)
    assert provider.calls == 13
    monkeypatch.setattr(RequestJournal, "save_event", original)
    run(experiment, provider, resume=True)
    report = analyze_durable(*experiment)
    assert provider.calls == report["accounting"]["recorded_requests"] == 24


def test_custom_order_is_frozen_and_cannot_change_on_resume(experiment):
    order = (
        "initial",
        "reliable_reviewer",
        "strict_reviewer",
        "strict_self",
        "reliable_self",
    )
    provider = Provider()
    run(experiment, provider, order=order)
    report = analyze_durable(*experiment)
    assert report["order"] == list(order)
    with pytest.raises(JournalBlocked, match="JOURNAL_IDENTITY_CHANGED"):
        run(experiment, provider, resume=True)


def test_auditor_rejects_rehashed_circuit_without_matching_errors(experiment):
    run(experiment, Provider())
    root = experiment[1]
    with sqlite3.connect(root / "journal.sqlite3") as db:
        db.execute(
            "UPDATE arms SET abort='SERVICE_ERROR_CIRCUIT_OPEN' WHERE name='strict_reviewer'"
        )
    path = root / "experiment.json"
    record = json.loads(path.read_text())
    record.update(status="stopped", reason="SERVICE_ERROR_CIRCUIT_OPEN")
    path.write_text(json.dumps(record), encoding="utf-8")
    with pytest.raises(ValueError, match="service circuit receipt evidence"):
        analyze_durable(*experiment)


def test_auditor_requires_the_frozen_order(experiment):
    run(experiment, Provider())
    path = experiment[1] / "protocol.json"
    protocol = json.loads(path.read_text())
    protocol["order"][1:3] = protocol["order"][1:3][::-1]
    # A coherent JSON hash still cannot replace the database identity.
    path.write_text(json.dumps(protocol), encoding="utf-8")
    record = json.loads((experiment[1] / "experiment.json").read_text())
    import hashlib

    record["protocol_sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
    (experiment[1] / "experiment.json").write_text(json.dumps(record), encoding="utf-8")
    with pytest.raises(ValueError, match="database identity differs"):
        analyze_durable(*experiment)


def test_non_service_protocol_failure_does_not_open_circuit(experiment):
    class Invalid(Provider):
        def complete(self, messages, **kwargs):
            reply = super().complete(messages, **kwargs)
            from dataclasses import replace

            return replace(reply, content=json.dumps({"wrong": True}))

    provider = Invalid()
    assert run(experiment, provider)["status"] == "finished"
    report = analyze_durable(*experiment)
    assert not report["policy_comparisons"]["self"]["strict_to_reliable"]["counts"][
        "joint_gained"
    ]
    assert report["accounting"]["unknown_usage_requests"] == 0
