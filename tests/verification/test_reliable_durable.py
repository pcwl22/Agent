import json
import sqlite3

import pytest
from test_durable_analysis import Provider

from app.verification.adjudication import AdjudicationConfig
from app.verification.baseline import RunConfig
from app.verification.durable_runner import run_durable
from app.verification.provider import ProviderError
from app.verification.request_journal import JournalBlocked, RequestJournal, fingerprint
from eval.contract_nli.analyze_durable import analyze_durable
from eval.contract_nli.prepare import write_split


@pytest.fixture
def experiment(dataset, tmp_path):
    write_split(tmp_path, "data", dataset)
    return tmp_path / "data", tmp_path / "run", tmp_path / "analysis"


def run(paths, provider, *, resume=False, controller="reliable"):
    return run_durable(
        paths[0] / "inputs.jsonl",
        paths[1],
        provider=provider,
        public_provider={"test_provider": "synthetic; no network"},
        config=RunConfig(concurrency=1, max_attempts=1, max_rate_limit_events=1),
        settings=AdjudicationConfig(),
        document_ids=("1",),
        resume=resume,
        controller=controller,
    )


def test_consistent_routing_is_receipt_audited_and_not_a_quality_gain(experiment):
    provider = Provider()
    assert run(experiment, provider)["status"] == "finished"
    report = analyze_durable(*experiment)
    assert provider.calls == report["accounting"]["recorded_requests"] == 12
    assert report["requests_linked_to_terminal_traces"] == 12
    assert report["receipt_only_requests_without_terminal_trace"] == 0
    assert report["paired_comparison_complete"]
    for mode in ("self", "reviewer"):
        arm = report["results"][mode]
        delivery = arm["delivery_metrics"]
        assert arm["metrics"]["accuracy"] == pytest.approx(1 / 3)
        assert delivery["consistent_skips"] == 3
        assert delivery["model_adjudications_completed"] == 0
        assert delivery["status_counts"]["completed"] == 3
        assert delivery["selected_quality_including_provisional"] == arm["metrics"]
        assert report["paired_revision_metrics"][mode]["counts"]["joint_gained"] == 0


class TimeoutOnce(Provider):
    def complete(self, messages, **kwargs):
        if self.calls == 6:
            self.calls += 1
            raise ProviderError("TIMEOUT", retryable=False)
        return super().complete(messages, **kwargs)


def test_provisional_delivery_quality_does_not_replace_strict_score(experiment):
    provider = TimeoutOnce()
    run(experiment, provider)
    report = analyze_durable(*experiment)
    strict = report["results"]["self"]["metrics"]
    delivery = report["results"]["self"]["delivery_metrics"]
    assert strict["accuracy"] == 0
    assert strict["cases"] == 3 and strict["status_counts"]["failed"] == 1
    assert delivery["status_counts"]["provisional"] == 1
    assert delivery["selected_quality_including_provisional"][
        "accuracy"
    ] == pytest.approx(1 / 3)
    assert (
        report["paired_revision_metrics"]["self"]["counts"]["regressed_to_no_decision"]
        == 1
    )
    assert report["accounting"]["unknown_usage_requests"] == 1
    assert report["requests_linked_to_terminal_traces"] == 12


def test_case_commit_interruption_replays_skip_without_duplicate_requests(
    experiment, monkeypatch
):
    original = RequestJournal.save_event

    def crash(journal, arm, case_id, event):
        if arm == "self":
            raise KeyboardInterrupt
        return original(journal, arm, case_id, event)

    monkeypatch.setattr(RequestJournal, "save_event", crash)
    provider = Provider()
    with pytest.raises(KeyboardInterrupt):
        run(experiment, provider)
    assert provider.calls == 7
    monkeypatch.setattr(RequestJournal, "save_event", original)
    assert run(experiment, provider, resume=True)["status"] == "finished"
    report = analyze_durable(*experiment)
    assert provider.calls == report["accounting"]["recorded_requests"] == 12
    with sqlite3.connect(experiment[1] / "journal.sqlite3") as db:
        event = json.loads(
            db.execute(
                "SELECT event FROM cases WHERE arm='self' ORDER BY case_id LIMIT 1"
            ).fetchone()[0]
        )
    assert event["durable_recovery"] == {"replayed_requests": 1, "new_requests": 0}
    assert event["controller_route"] == "skipped_no_change"


def test_unfinished_reliable_run_defers_all_gold_and_delivery_scoring(
    experiment, monkeypatch
):
    original = RequestJournal.save_event

    def crash(journal, arm, case_id, event):
        if arm == "self":
            raise KeyboardInterrupt
        return original(journal, arm, case_id, event)

    monkeypatch.setattr(RequestJournal, "save_event", crash)
    with pytest.raises(KeyboardInterrupt):
        run(experiment, Provider())
    (experiment[0] / "gold.jsonl").write_text("must not be opened", encoding="utf-8")
    report = analyze_durable(*experiment)
    assert report["full_arms"] == ["initial"] and report["scored_arms"] == []
    assert report["results"]["self"]["delivery_metrics"] is None
    assert report["receipt_only_requests_without_terminal_trace"] == 1
    assert not (experiment[2] / "dataset/gold.jsonl").exists()


def test_first_429_stops_all_arms_without_scoring_provisional_partial_arm(experiment):
    provider = Provider(fail_at=7)
    assert run(experiment, provider)["status"] == "stopped"
    report = analyze_durable(*experiment)
    assert provider.calls == 7
    assert report["results"]["self"]["delivery_metrics"] is None
    with sqlite3.connect(experiment[1] / "journal.sqlite3") as db:
        event = json.loads(
            db.execute("SELECT event FROM cases WHERE arm='self'").fetchone()[0]
        )
    assert event["delivery"]["status"] == "provisional"
    assert event["decision"]["status"] == "failed"
    assert run(experiment, provider, resume=True)["status"] == "stopped"
    assert provider.calls == 7


def test_controller_cannot_change_on_resume(experiment):
    provider = Provider()
    run(experiment, provider, controller="strict")
    with pytest.raises(JournalBlocked, match="JOURNAL_IDENTITY_CHANGED"):
        run(experiment, provider, resume=True)
    assert provider.calls == 18


@pytest.mark.parametrize("tamper", ["proof", "delivery", "missing_judge"])
def test_rehashed_controller_metadata_still_requires_valid_routing(experiment, tamper):
    run(experiment, Provider())
    root = experiment[1]
    with sqlite3.connect(root / "journal.sqlite3") as db:
        rowid, raw = db.execute(
            "SELECT rowid,event FROM cases WHERE arm='self' ORDER BY case_id LIMIT 1"
        ).fetchone()
        event = json.loads(raw)
        if tamper == "proof":
            event["consistency_proof"]["proposal_answer_sha256"] = "0" * 64
        elif tamper == "delivery":
            event["delivery"]["review_status"] = "completed"
            event["delivery"]["source"] = "review"
        else:
            event["consistency_proof"] = None
            event["controller_route"] = "assessment_incomplete"
            event["decision"] = event["stages"][0]["event"]["decision"]
            event["delivery"].update(
                strict_decision=event["decision"],
                selected_decision=event["decision"],
                review_status="completed",
                source="review",
            )
        db.execute(
            "UPDATE cases SET event=?,event_hash=? WHERE rowid=?",
            (json.dumps(event), fingerprint(event), rowid),
        )
        rows = [
            json.loads(r[0])
            for r in db.execute(
                "SELECT event FROM cases WHERE arm='self' ORDER BY case_id"
            )
        ]
    for filename, records in (
        ("events", rows),
        ("predictions", [r["decision"] for r in rows]),
    ):
        (root / "self" / (filename + ".jsonl")).write_text(
            "".join(json.dumps(r) + "\n" for r in records), encoding="utf-8"
        )
    with pytest.raises(ValueError):
        analyze_durable(*experiment)
    assert not experiment[2].exists()
