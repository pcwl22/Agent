import json

import pytest
from test_durable_analysis import Provider

from app.verification.provider import ProviderError
from eval.contract_nli.prepare import write_split
from eval.contract_nli.run_controller_comparison import execute, prepare
from scripts.report_controller_comparison import collect, markdown


@pytest.fixture
def pilot(dataset, tmp_path, monkeypatch):
    from app.verification import baseline

    write_split(tmp_path, "data", dataset)
    data, root = tmp_path / "data", tmp_path / "pilot"
    prepare(data, root, {}, document_id="1", count=3)
    clock = [1000.0]
    monkeypatch.setattr(baseline.time, "time", lambda: clock[0])
    monkeypatch.setattr(baseline.time, "monotonic", lambda: clock[0])
    return data, root, clock


def test_report_matches_audit_and_never_opens_original_gold(pilot):
    data, root, clock = pilot

    class Spaced(Provider):
        def complete(self, messages, **kwargs):
            reply = super().complete(messages, **kwargs)
            clock[0] += 11
            return reply

    provider = Spaced()
    result = execute(data, root, provider, {})
    (data / "gold.jsonl").write_text(
        "must not be opened during export", encoding="utf-8"
    )
    report = collect(root)
    assert provider.calls == report["accounting"]["recorded_requests"] == 24
    assert report["policy_comparisons"] == result["audit"]["policy_comparisons"]
    assert report["cost_amount"] is None
    assert report["paired_comparison_complete"]
    assert report["persisted_delivery_status_counts"]["reliable_self"] == {
        "completed": 3
    }
    assert "strict_self" in markdown(report)


def test_partial_stop_stays_unscored_in_table(pilot):
    data, root, clock = pilot

    class Failures(Provider):
        def complete(self, messages, **kwargs):
            self.calls += 1
            clock[0] += 11
            raise ProviderError("TIMEOUT", retryable=False)

    provider = Failures()
    execute(data, root, provider, {})
    report = collect(root)
    assert report["reason"] == "SERVICE_ERROR_CIRCUIT_OPEN"
    assert provider.calls == 3
    assert report["policy_comparisons"] == {}
    assert report["provider_error_counts"] == {"TIMEOUT": 3}
    assert "未评分" in markdown(report)
    assert all(r["metrics"] is None for r in report["results"].values())
    assert report["persisted_delivery_status_counts"]["reliable_self"] == {}


def test_export_rejects_audit_summary_change(pilot):
    data, root, clock = pilot

    class Spaced(Provider):
        def complete(self, messages, **kwargs):
            reply = super().complete(messages, **kwargs)
            clock[0] += 11
            return reply

    execute(data, root, Spaced(), {})
    path = root / "analysis/summary.json"
    row = json.loads(path.read_text())
    row["accounting"]["recorded_requests"] += 1
    path.write_text(json.dumps(row), encoding="utf-8")
    with pytest.raises(ValueError, match="published audit differs"):
        collect(root)
