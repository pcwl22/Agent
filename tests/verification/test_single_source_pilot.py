"""Same frozen cohort and budgets using the single original presentation."""

import json

import pytest
from test_flat_citation_pilot import factory, prepared
from test_flat_citations import action

from app.verification import single_source as single
from app.verification.provider import ProviderError
from scripts import run_flat_citation_pilot as pilot

__all__ = ["prepared"]


@pytest.fixture
def single_prepared(prepared):
    old, profile, tasks = prepared
    source = pilot.Path(pilot.read(old / "plan.json")["source_root"])
    root = old.parent / "single"
    plan = pilot.prepare(root, source, profile, source_protocol=single.VERSION)
    old_plan = pilot.read(old / "plan.json")
    assert plan["case_ids"] == old_plan["case_ids"]
    assert (
        plan["config"] == old_plan["config"]
        and plan["settings"] == old_plan["settings"]
    )
    return root, profile, tasks


def test_same_seven_tasks_one_source_actual_request_and_independent_replays(
    single_prepared, monkeypatch
):
    root, profile, tasks = single_prepared
    original, sent = pilot.Path.read_bytes, []

    def no_gold(path):
        assert path.name != "gold.jsonl"
        return original(path)

    with monkeypatch.context() as guard:
        guard.setattr(pilot.Path, "read_bytes", no_gold)
        pilot.execute(root, profile, factory([action(t) for t in tasks], sent))
    assert len(sent) == 7
    for prompt, task in zip(sent, tasks, strict=True):
        views = [
            json.loads(m["content"])["controller_source_view"]
            for m in prompt
            if m["role"] == "user"
            and "controller_source_view" in json.loads(m["content"])
        ]
        assert len(views) == 1 and views[0]["contract_text"] == task.text
    report = pilot.audit(root, root / "analysis")
    assert report["public_completed"] == report["label_correct"] == 6
    assert report["public_full_source_coverage_cases"] == 6
    assert report["source_protocol"] == single.VERSION
    assert report == pilot.audit(root, root / "recheck")
    with pytest.raises(ValueError, match="never resend"):
        pilot.execute(root, profile, factory([], sent))
    assert len(sent) == 7


@pytest.mark.parametrize("code", ["HTTP_429", "HTTP_401", "CREDENTIAL_ECHO"])
def test_stop_missing_denominator_same_under_new_source(single_prepared, code):
    root, profile, tasks = single_prepared
    sent = []
    pilot.execute(root, profile, factory([action(tasks[0]), ProviderError(code)], sent))
    report = pilot.audit(root, root / "analysis")
    assert (
        report["metrics"]["status_counts"] == {"failed": 1, "missing": 5}
        and len(sent) == 2
    )


def test_short_failure_and_unknown_interrupt_do_not_start_public(single_prepared):
    root, profile, _ = single_prepared
    sent = []
    pilot.execute(root, profile, factory([{"answer": action()}], sent))
    report = pilot.audit(root, root / "analysis")
    assert (
        not report["smoke_gate_passed"]
        and report["public_cases_collected"] == 0
        and len(sent) == 1
    )


def test_unknown_interruption_blocks_resend_and_audit(single_prepared):
    root, profile, _ = single_prepared
    sent = []
    with pytest.raises(KeyboardInterrupt):
        pilot.execute(root, profile, factory([KeyboardInterrupt()], sent))
    with pytest.raises(ValueError, match="never resend"):
        pilot.execute(root, profile, factory([], sent))
    with pytest.raises(ValueError, match="incomplete collection"):
        pilot.audit(root, root / "analysis")
    assert len(sent) == 1


def test_three_service_errors_keep_missing_cases(single_prepared):
    root, profile, tasks = single_prepared
    sent = []
    pilot.execute(
        root,
        profile,
        factory(
            [action(tasks[0]), *[ProviderError("TIMEOUT") for _ in range(3)]], sent
        ),
    )
    report = pilot.audit(root, root / "analysis")
    assert report["reason"] == "SERVICE_ERROR_CIRCUIT_OPEN" and len(sent) == 4
    assert report["metrics"]["status_counts"] == {"failed": 3, "missing": 3}
