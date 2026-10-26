import json
import sqlite3

import pytest
from test_durable_analysis import Provider

from app.verification.adjudication import AdjudicationConfig
from app.verification.baseline import RunConfig
from eval.contract_nli.prepare import write_split
from eval.contract_nli.run_durable_repeated import audit_batch, run_repeated
from scripts.report_durable_repeated import export


@pytest.fixture
def paths(dataset, tmp_path):
    write_split(tmp_path, "data", dataset)
    return tmp_path / "data", tmp_path / "batch", tmp_path / "report"


def collect(paths, provider):
    run_repeated(
        paths[0],
        paths[1],
        provider=provider,
        public_provider={},
        config=RunConfig(concurrency=1, max_rate_limit_events=1),
        settings=AdjudicationConfig(),
        document_ids=("1",),
        repeats=2,
    )
    audit_batch(paths[0], paths[1], paths[1] / "analysis")


def test_export_uses_audit_without_accessing_gold_or_more_calls(paths):
    provider = Provider()
    collect(paths, provider)
    (paths[0] / "gold.jsonl").unlink()
    report = export(paths[1], paths[2])
    assert provider.calls == 36
    assert report["unique_cases"] == 3
    assert report["complete_paired_repeats"] == ["repeat-1", "repeat-2"]
    assert report["accounting"]["recorded_requests"] == 36
    assert report["cost"] is None
    for repeat in report["results"]:
        for arm in repeat["arms"].values():
            assert arm["timing"]["request_latency_samples"] == 6
            assert arm["label_correct"] == 1
            assert arm["metrics"]["cases"] == 3
    assert "1/3" in (paths[2] / "report.md").read_text(encoding="utf-8")


def test_partial_failure_keeps_unknown_usage_and_unscored_arm(paths):
    provider = Provider(fail_at=8)
    collect(paths, provider)
    report = export(paths[1], paths[2])
    assert report["complete_paired_repeats"] == []
    assert report["unrun_repeats"] == ["repeat-2"]
    assert report["accounting"]["recorded_requests"] == 8
    assert report["accounting"]["unknown_usage_requests"] == 1
    arms = report["results"][0]["arms"]
    assert arms["self"]["metrics"] is None
    assert arms["self"]["label_correct"] is None
    assert arms["self"]["provider_errors"] == {"HTTP_429": 1}
    assert arms["reviewer"]["timing"]["request_seconds_median"] is None
    assert "未评分" in (paths[2] / "report.md").read_text(encoding="utf-8")


def test_running_batch_does_not_export(paths):
    paths[1].mkdir()
    (paths[1] / "batch.json").write_text(json.dumps({"status": "running"}))
    (paths[1] / "plan.json").write_text("{}")
    (paths[0] / "gold.jsonl").unlink()
    with pytest.raises(ValueError, match="collection has not ended"):
        export(paths[1], paths[2])
    assert not paths[2].exists()


def test_changed_audit_database_rejected_without_export(paths):
    collect(paths, Provider())
    db = sqlite3.connect(paths[1] / "analysis/repeat-1/journal.sqlite3")
    with db:
        db.execute("UPDATE arms SET started=started+1")
    db.close()
    with pytest.raises(ValueError, match="audit snapshot differs"):
        export(paths[1], paths[2])
    assert not paths[2].exists()
