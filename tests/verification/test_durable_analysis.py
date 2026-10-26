import json
import sqlite3

import pytest

from app.verification.adjudication import AdjudicationConfig
from app.verification.baseline import RunConfig
from app.verification.durable_runner import run_durable
from app.verification.provider import Completion, ProviderError
from app.verification.request_journal import RequestJournal, fingerprint, writer_lock
from eval.contract_nli.analyze_durable import analyze_durable
from eval.contract_nli.prepare import write_split


class Provider:
    def __init__(self, fail_at=None):
        self.calls = 0
        self.fail_at = fail_at

    def complete(self, messages, **kwargs):
        self.calls += 1
        if self.calls == self.fail_at:
            raise ProviderError("HTTP_429", retryable=True)
        system = messages[0]["content"]
        answer = {
            "outcome": "Entailment",
            "citations": [{"span_id": 0, "quote": "Staff may read."}],
            "reason": "Source.",
        }
        if '"Adjudication"' in system:
            action = {
                "kind": "adjudication",
                "candidate": "initial",
                "outcome": "Entailment",
                "reason": "Keep.",
            }
        elif '"Assessment"' in system:
            action = {"kind": "assessment", "proposal": answer}
        elif not any(m["role"] == "assistant" for m in messages):
            action = {
                "kind": "tool",
                "request": {"operation": "read_document", "length": 8000},
            }
        else:
            action = {"kind": "decision", "answer": answer}
        return Completion(
            json.dumps(action),
            "fake",
            "id",
            "stop",
            {"prompt_tokens": 10, "completion_tokens": 5},
        )


@pytest.fixture
def experiment(dataset, tmp_path):
    write_split(tmp_path, "data", dataset)
    return tmp_path / "data", tmp_path / "run", tmp_path / "analysis"


def run(paths, provider, resume=False):
    data, root, _ = paths
    return run_durable(
        data / "inputs.jsonl",
        root,
        provider=provider,
        public_provider={},
        config=RunConfig(concurrency=1, max_rate_limit_events=1),
        settings=AdjudicationConfig(),
        document_ids=("1",),
        resume=resume,
    )


def test_complete_audit_scores_and_does_not_change_source(experiment):
    provider = Provider()
    run(experiment, provider)
    root = experiment[1]
    before = {str(p): p.read_bytes() for p in root.rglob("*") if p.is_file()}
    report = analyze_durable(*experiment)
    assert provider.calls == 18
    assert report["accounting"]["recorded_requests"] == 18
    assert report["accounting"]["known_prompt_tokens"] == 180
    assert report["requests_linked_to_terminal_traces"] == 18
    assert report["paired_comparison_complete"]
    assert report["results"]["initial"]["metrics"]["accuracy"] == pytest.approx(1 / 3)
    assert report["results"]["self"]["metrics"]["cases"] == 3
    assert before == {str(p): p.read_bytes() for p in root.rglob("*") if p.is_file()}


def test_stop_does_not_score_partial_arm(experiment):
    provider = Provider(fail_at=8)
    run(experiment, provider)
    report = analyze_durable(*experiment)
    assert report["full_arms"] == ["initial"]
    assert not report["paired_comparison_complete"]
    assert report["paired_revision_metrics"] == {}
    assert report["results"]["self"]["metrics"] is None
    assert report["results"]["reviewer"]["metrics"] is None
    assert report["accounting"]["recorded_requests"] == 8
    assert report["accounting"]["unknown_usage_requests"] == 1


def test_replayed_responses_counted_once(experiment, monkeypatch):
    original = RequestJournal.save_event
    fired = False

    def crash(journal, arm, case_id, event):
        nonlocal fired
        if arm == "self" and not fired:
            fired = True
            raise KeyboardInterrupt
        return original(journal, arm, case_id, event)

    monkeypatch.setattr(RequestJournal, "save_event", crash)
    provider = Provider()
    with pytest.raises(KeyboardInterrupt):
        run(experiment, provider)
    monkeypatch.setattr(RequestJournal, "save_event", original)
    run(experiment, provider, resume=True)
    result = analyze_durable(*experiment)
    assert provider.calls == 18
    assert result["accounting"]["recorded_requests"] == 18
    assert result["accounting"]["known_prompt_tokens"] == 180


def test_unknown_inflight_remains_operational_only(experiment):
    class Crash(Provider):
        def complete(self, *args, **kwargs):
            raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        run(experiment, Crash())
    run(experiment, Provider(), resume=True)
    result = analyze_durable(*experiment)
    assert result["accounting"]["unknown_inflight"] == 1
    assert result["accounting"]["recorded_requests"] == 0
    assert result["full_arms"] == []
    assert all(r["metrics"] is None for r in result["results"].values())


@pytest.mark.parametrize(
    "change",
    [
        "request_hash",
        "tokens",
        "response",
        "initial_ref",
        "tool",
        "prediction",
        "accounting",
        "snapshot",
        "position",
        "gold",
    ],
)
def test_cross_audit_rejects_inconsistency_even_with_rehashed_receipts(
    experiment, change
):
    run(experiment, Provider())
    data, root, output = experiment
    with sqlite3.connect(root / "journal.sqlite3") as db:
        if change == "request_hash":
            db.execute(
                "UPDATE requests SET request_hash=? WHERE arm='initial'", ("0" * 64,)
            )
        elif change == "tokens":
            db.execute("UPDATE requests SET tokens=tokens+1 WHERE arm='initial'")
        elif change == "position":
            db.execute("UPDATE requests SET position=position+10")
        elif change == "response":
            rowid, raw = db.execute(
                "SELECT rowid,receipt FROM requests WHERE state='done' LIMIT 1"
            ).fetchone()
            payload = json.loads(raw)
            payload["completion"]["usage"]["prompt_tokens"] += 100
            db.execute(
                "UPDATE requests SET receipt=?,receipt_hash=? WHERE rowid=?",
                (json.dumps(payload), fingerprint(payload), rowid),
            )
        elif change in {"initial_ref", "tool"}:
            rowid, raw = db.execute(
                "SELECT rowid,event FROM cases WHERE arm='self' LIMIT 1"
            ).fetchone()
            event = json.loads(raw)
            if change == "initial_ref":
                event["initial_event_sha256"] = "0" * 64
            else:
                event["stages"][0]["event"]["tool_calls"][0]["result"]["passages"][0][
                    "text"
                ] = "Changed."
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
            (root / "self/events.jsonl").write_text(
                "".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8"
            )
    if change == "prediction":
        p = root / "initial/predictions.jsonl"
        p.write_text("", encoding="utf-8")
    elif change == "accounting":
        p = root / "experiment.json"
        row = json.loads(p.read_text())
        row["accounting"]["recorded_requests"] += 1
        p.write_text(json.dumps(row), encoding="utf-8")
    elif change == "snapshot":
        (root / "code/app/verification/agent.py").write_text(
            "# changed\n", encoding="utf-8"
        )
    elif change == "gold":
        p = data / "gold.jsonl"
        p.write_text(p.read_text() + "\n", encoding="utf-8")
    errors = {
        "request_hash": "request fingerprint",
        "tokens": "token reservation",
        "response": "provider receipt",
        "initial_ref": "exact shared initial",
        "tool": "tool",
        "prediction": "exported predictions",
        "accounting": "summary request accounting",
        "snapshot": "source snapshot",
        "position": "positions differ",
        "gold": "gold source hash",
    }
    with pytest.raises(ValueError, match=errors[change]):
        analyze_durable(*experiment)
    assert not output.exists()


def test_active_writer_refused(experiment):
    run(experiment, Provider())
    with writer_lock(experiment[1] / "writer.lock"), pytest.raises(OSError):
        analyze_durable(*experiment)


def test_interrupted_collection_does_not_open_gold(experiment, monkeypatch):
    original = RequestJournal.save_event

    def crash(journal, arm, case_id, event):
        if arm == "self":
            raise KeyboardInterrupt
        return original(journal, arm, case_id, event)

    monkeypatch.setattr(RequestJournal, "save_event", crash)
    provider = Provider()
    with pytest.raises(KeyboardInterrupt):
        run(experiment, provider)
    # Even though initial is complete, a recoverable run must remain blind.
    (experiment[0] / "gold.jsonl").write_text("not gold", encoding="utf-8")
    result = analyze_durable(*experiment)
    assert result["full_arms"] == ["initial"]
    assert result["scored_arms"] == []
    assert result["receipt_only_requests_without_terminal_trace"] == 2
    assert result["requests_linked_to_terminal_traces"] == 6
    assert result["results"]["initial"]["metrics"] is None
    assert not (experiment[2] / "dataset/gold.jsonl").exists()


@pytest.mark.parametrize("change", ["timeout", "stage_calls"])
def test_receipt_budget_checks_before_scoring(experiment, change):
    run(experiment, Provider())
    with sqlite3.connect(experiment[1] / "journal.sqlite3") as db:
        if change == "timeout":
            db.execute("UPDATE requests SET timeout=1000")
        else:
            row = list(
                db.execute(
                    "SELECT * FROM requests WHERE arm='initial' AND position=1 LIMIT 1"
                ).fetchone()
            )
            for position in range(2, 11):
                row[3] = position
                db.execute("INSERT INTO requests VALUES (?,?,?,?,?,?,?,?,?,?,?)", row)
    with pytest.raises(
        ValueError, match="timeout" if change == "timeout" else "stage budget"
    ):
        analyze_durable(*experiment)
