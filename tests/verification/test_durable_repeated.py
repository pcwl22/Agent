import json

import pytest
from test_durable_analysis import Provider

from verification.adjudication import AdjudicationConfig
from verification.agent import AgentConfig
from verification.baseline import RunConfig
from verification.request_journal import RequestJournal
from eval.contract_nli.prepare import write_split
from eval.contract_nli.run_durable_repeated import audit_batch, run_repeated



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
def paths(dataset, tmp_path):
    write_split(tmp_path, "data", dataset)
    return tmp_path / "data", tmp_path / "batch", tmp_path / "audit"


def run(paths, provider, **kwargs):
    return run_repeated(
        paths[0],
        paths[1],
        provider=provider,
        public_provider={},
        config=RunConfig(concurrency=1, max_rate_limit_events=1),
        settings=_wide_budget_settings(),
        document_ids=("1",),
        repeats=2,
        **kwargs,
    )


def test_complete_repeats_collect_without_gold_then_audit(paths):
    gold = paths[0] / "gold.jsonl"
    saved = gold.read_bytes()
    gold.unlink()
    provider = Provider()
    assert run(paths, provider)["status"] == "finished"
    assert provider.calls == 36
    gold.write_bytes(saved)
    report = audit_batch(*paths)
    assert report["complete_paired_repeats"] == ["repeat-1", "repeat-2"]
    assert report["accounting"]["recorded_requests"] == 36
    assert len(report["results"]) == 2
    assert all(r["unique_cases"] == 3 for r in report["results"])
    with pytest.raises(ValueError, match="terminal batch"):
        run(paths, provider, resume=True)
    assert provider.calls == 36


def test_429_stops_remaining_repeats_and_partial_arm_not_scored(paths):
    provider = Provider(fail_at=8)
    record = run(paths, provider)
    assert record["status"] == "stopped"
    assert record["unrun_repeats"] == ["repeat-2"]
    assert provider.calls == 8
    assert not (paths[1] / "repeat-2").exists()
    report = audit_batch(*paths)
    assert report["complete_paired_repeats"] == []
    assert report["results"][0]["scored_arms"] == ["initial"]
    assert report["results"][0]["results"]["self"]["metrics"] is None


def test_interruption_defers_gold_then_replays_without_new_calls(paths, monkeypatch):
    original = RequestJournal.save_event
    injected = False

    def interrupt_once(journal, arm, case_id, event):
        nonlocal injected
        if arm == "self" and not injected:
            injected = True
            raise KeyboardInterrupt()
        return original(journal, arm, case_id, event)

    monkeypatch.setattr(RequestJournal, "save_event", interrupt_once)
    provider = Provider()
    with pytest.raises(KeyboardInterrupt):
        run(paths, provider)
    assert provider.calls == 8
    with pytest.raises(ValueError, match="do not read gold"):
        audit_batch(*paths)
    assert not paths[2].exists()
    assert run(paths, provider, resume=True)["status"] == "finished"
    assert provider.calls == 36
    assert audit_batch(*paths)["accounting"]["recorded_requests"] == 36


def test_unknown_inflight_blocks_batch_and_later_repeats(paths):
    class Crash(Provider):
        def complete(self, *args, **kwargs):
            if self.calls == 2:
                raise KeyboardInterrupt()
            return super().complete(*args, **kwargs)

    provider = Crash()
    with pytest.raises(KeyboardInterrupt):
        run(paths, provider)
    record = run(paths, provider, resume=True)
    assert record["status"] == "blocked"
    assert provider.calls == 2
    assert not (paths[1] / "repeat-2").exists()
    with pytest.raises(ValueError, match="do not read gold"):
        audit_batch(*paths)


def test_audit_rejects_changed_batch_profile(paths):
    run(paths, Provider())
    plan_path = paths[1] / "plan.json"
    plan = json.loads(plan_path.read_text())
    plan["profiles"]["initial"]["policy"] = "changed"
    plan_path.write_text(json.dumps(plan))
    with pytest.raises(ValueError, match="frozen plan"):
        audit_batch(*paths)
