import json

import pytest
from test_durable_analysis import Provider

from eval.contract_nli.prepare import write_split
from eval.contract_nli.run_controller_comparison import execute, prepare, validate_plan


@pytest.fixture
def pilot(dataset, tmp_path):
    write_split(tmp_path, "data", dataset)
    return tmp_path / "data", tmp_path / "pilot"


def test_preparation_and_validation_are_blind_to_gold(pilot):
    data, root = pilot
    (data / "gold.jsonl").write_text("unreadable gold", encoding="utf-8")
    plan = prepare(data, root, {}, document_id="1", count=2)
    assert len(plan["case_ids"]) == 2
    assert not (root / "dataset/gold.jsonl").exists()
    assert validate_plan(data, root, {}) == plan


@pytest.mark.parametrize("target", ["plan", "input", "snapshot", "provider"])
def test_frozen_changes_block_before_any_model_request(pilot, target):
    data, root = pilot
    plan = prepare(data, root, {}, document_id="1", count=1)
    if target == "plan":
        path = root / "plan.json"
        row = json.loads(path.read_text())
        row["config_per_arm"]["min_request_interval"] = 0
        path.write_text(json.dumps(row), encoding="utf-8")
    elif target == "input":
        path = root / "dataset/inputs.jsonl"
        path.write_text(path.read_text() + "\n", encoding="utf-8")
    elif target == "snapshot":
        name = next(iter(plan["sources"]))
        (root / "code" / name).write_text("# altered", encoding="utf-8")
    provider = Provider()
    with pytest.raises(ValueError):
        execute(
            data, root, provider, {"different": True} if target == "provider" else {}
        )
    assert provider.calls == 0 and not (root / "run").exists()


def test_execute_audits_and_refuses_terminal_rerun(pilot, monkeypatch):
    # No real wait/network in this test. The prepared settings remain unchanged.
    from app.verification import baseline

    data, root = pilot
    prepare(data, root, {}, document_id="1", count=1)
    original = baseline.Budget.reserve

    def immediate(budget, tokens, *, deadline=None):
        budget.next_request_at = 0
        return original(budget, tokens, deadline=deadline)

    monkeypatch.setattr(baseline.Budget, "reserve", immediate)
    # Audit must verify actual spacing, so advance the persisted timestamps with
    # the same artificial clock used by the inference budget.
    clock = [1000.0]
    monkeypatch.setattr(baseline.time, "time", lambda: clock[0])
    monkeypatch.setattr(baseline.time, "monotonic", lambda: clock[0])

    class Spaced(Provider):
        def complete(self, messages, **kwargs):
            result = super().complete(messages, **kwargs)
            clock[0] += 11
            return result

    provider = Spaced()
    result = execute(data, root, provider, {})
    assert result["audit"]["paired_comparison_complete"]
    assert provider.calls == 8
    with pytest.raises(ValueError, match="terminal pilot"):
        execute(data, root, provider, {}, resume=True)
    assert provider.calls == 8
