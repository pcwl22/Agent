"""No-network checks for a fresh scoped multi-provider full-text diagnostic."""

import json
import sqlite3
from itertools import count

import pytest
from test_direct_action_chain import fast_budget, pilot_dataset

from app.verification.provider import Completion, ProviderConfig, ProviderError
from scripts import run_scoped_fulltext_pilot as pilot
from scripts.verification_model_scope import policy


@pytest.fixture
def prepared(tmp_path, monkeypatch):
    dataset, _ = pilot_dataset(tmp_path, count=6)
    root = tmp_path / "pilot"
    profiles = {
        s: ProviderConfig(
            f"https://site{s}.example/v1/chat/completions",
            "catalog-only",
            f"private-{s}",
            s,
        )
        for s in (1, 2, 3)
    }

    def fetch(profile, **kwargs):
        return {
            **pilot.identity(profile),
            "status": "ok",
            "error_code": None,
            "models": [m for s, m in pilot.PRIORITY if s == profile.site],
        }

    pilot.catalog(root, profiles, fetch)
    plan = pilot.prepare(root, dataset, profiles)
    fast_budget(monkeypatch)
    clock = count(2000000000, 10)

    def tick(self):
        value = next(clock)
        with self.db:
            self.db.execute(
                "INSERT OR REPLACE INTO meta VALUES ('clock', ?)", (str(value),)
            )
        return value

    monkeypatch.setattr(pilot.RequestJournal, "tick", tick)
    return root, dataset, profiles, plan


def factory(sent, sequence=None):
    queue = list(sequence) if sequence is not None else None

    class Fake:
        def __init__(self, profile, observer):
            self.profile, self.observer = profile, observer

        def complete(self, messages, **kwargs):
            assert len(messages) == 2 and "contract_text" in json.loads(
                messages[1]["content"]
            )
            sent.append(self.profile.model)
            self.observer({"event": "request_started"})
            result = queue.pop(0) if queue else None
            if isinstance(result, BaseException):
                if isinstance(result, ProviderError):
                    self.observer({"event": "failure", "error_code": result.code})
                raise result
            self.observer({"event": "decoded"})
            return Completion(
                result
                or '{"status":"completed","label":"Entailment","evidence_span_ids":[0],"reason":"Source supports."}',
                self.profile.model,
                "offline",
                "stop",
                {"prompt_tokens": 10, "completion_tokens": 5},
            )

    return Fake


def test_all_scoped_candidates_same_inputs_gold_only_after_collection(
    prepared, monkeypatch
):
    from pathlib import Path

    root, _, profiles, plan = prepared
    assert len(plan["candidates"]) == 5 and plan["config"]["max_calls"] == 30
    assert all(
        c["candidate_scope"] == policy(c["provider"]["requested_model"])
        for c in plan["candidates"]
    )
    original = Path.read_bytes
    sent = []

    def no_gold(path):
        assert path.name != "gold.jsonl"
        return original(path)

    with monkeypatch.context() as guard:
        guard.setattr(Path, "read_bytes", no_gold)
        state = pilot.execute(root, profiles, factory(sent))
    assert state["status"] == "finished" and len(sent) == 30
    summary = pilot.audit(root, root / "audit")
    assert (
        summary["accounting"]["recorded_requests"]
        == summary["accounting"]["known_usage_requests"]
        == 30
    )
    assert all(
        r["case_count"] == 6 and r["metrics"]["accuracy"] == 1
        for r in summary["results"]
    )
    assert summary == pilot.audit(root, root / "recheck")
    with pytest.raises(ValueError, match="never resend"):
        pilot.execute(root, profiles, factory(sent))


@pytest.mark.parametrize("code", ["HTTP_429", "HTTP_401", "CREDENTIAL_ECHO"])
def test_global_stop_preserves_unrun_candidate_denominators(prepared, code):
    root, _, profiles, _ = prepared
    sent = []
    state = pilot.execute(root, profiles, factory(sent, [ProviderError(code)]))
    assert state["status"] == "stopped" and len(sent) == 1
    report = pilot.audit(root, root / "audit")
    assert report["results"][0]["metrics"]["status_counts"] == {
        "failed": 1,
        "missing": 5,
    }
    assert all(
        r["metrics"]["status_counts"] == {"missing": 6} for r in report["results"][1:]
    )
    assert report["accounting"]["unknown_usage_requests"] == 1


def test_service_circuit_spans_candidate_boundaries(prepared):
    root, _, profiles, _ = prepared
    sent = []
    responses = [None] * 5 + [
        ProviderError("HTTP_503"),
        ProviderError("TIMEOUT"),
        ProviderError("HTTP_503"),
    ]
    state = pilot.execute(root, profiles, factory(sent, responses))
    assert state["reason"] == "SERVICE_ERROR_CIRCUIT_OPEN" and len(sent) == 8
    assert pilot.audit(root, root / "audit")["reason"] == state["reason"]


def test_nested_invalid_output_is_not_repaired(prepared):
    root, _, profiles, _ = prepared
    sent = []
    pilot.execute(
        root,
        profiles,
        factory(
            sent,
            [
                '{"answer":{"status":"completed","label":"Entailment","evidence_span_ids":[0]}}'
            ],
        ),
    )
    result = pilot.audit(root, root / "audit")
    assert result["results"][0]["metrics"]["status_counts"] == {
        "failed": 1,
        "completed": 5,
    }
    assert result["results"][0]["metrics"]["accuracy"] == 5 / 6
    assert len(sent) == 30


def test_unknown_interrupt_blocks_scoring_and_resend(prepared):
    root, _, profiles, _ = prepared
    sent = []
    with pytest.raises(KeyboardInterrupt):
        pilot.execute(root, profiles, factory(sent, [KeyboardInterrupt()]))
    assert pilot.read(root / "collection.json")["accounting"]["unknown_inflight"] == 1
    with pytest.raises(ValueError, match="never resend"):
        pilot.execute(root, profiles, factory(sent))
    with pytest.raises(ValueError, match="incomplete collection"):
        pilot.audit(root, root / "audit")
    assert len(sent) == 1


@pytest.mark.parametrize("change", ["inputs", "snapshot"])
def test_freeze_change_blocks_first_request(prepared, change):
    root, dataset, profiles, plan = prepared
    path = (
        dataset / "inputs.jsonl"
        if change == "inputs"
        else root / "code" / next(iter(plan["sources"]))
    )
    path.write_bytes(path.read_bytes() + b"\n")
    sent = []
    with pytest.raises(ValueError):
        pilot.execute(root, profiles, factory(sent))
    assert sent == []


def test_replay_rejects_terminal_tampering_even_with_rehashed_event(prepared):
    root, _, profiles, _ = prepared
    pilot.execute(root, profiles, factory([]))
    with sqlite3.connect(root / "journal.sqlite3") as db:
        row = db.execute(
            "SELECT arm,case_id,event FROM cases ORDER BY rowid LIMIT 1"
        ).fetchone()
        event = json.loads(row[2])
        event["decision"]["label"] = "Contradiction"
        db.execute(
            "UPDATE cases SET event=?,event_hash=? WHERE arm=? AND case_id=?",
            (json.dumps(event), pilot.fingerprint(event), *row[:2]),
        )
    with pytest.raises(ValueError, match="raw decision replay differs"):
        pilot.audit(root, root / "audit")


@pytest.mark.parametrize("code", ["HTTP_429", "CREDENTIAL_ECHO"])
def test_catalog_stop_prevents_any_inference_preparation(tmp_path, code):
    root = tmp_path / "pilot"
    profiles = {
        1: ProviderConfig(
            "https://site1.example/v1/chat/completions", "catalog-only", "private-1", 1
        )
    }
    result = pilot.catalog(
        root,
        profiles,
        lambda p, **kwargs: {
            **pilot.identity(p),
            "models": [],
            "status": "error",
            "error_code": code,
        },
    )
    assert result["status"] == "stopped"
    with pytest.raises(ValueError, match="catalog stop"):
        pilot.prepare(root, tmp_path / "not-opened", profiles)


def test_scope_rejected_before_catalog_dispatch(tmp_path, monkeypatch):
    monkeypatch.setattr(pilot, "PRIORITY", [(1, "mistral-small-latest")])
    root = tmp_path / "pilot"
    with pytest.raises(ValueError, match="MODEL_FAMILY_NOT_ALLOWED"):
        pilot.catalog(
            root,
            {
                1: ProviderConfig(
                    "https://site1.example/v1/chat/completions",
                    "catalog-only",
                    "private",
                    1,
                )
            },
            lambda *a, **k: pytest.fail("sent"),
        )
    assert not root.exists()
