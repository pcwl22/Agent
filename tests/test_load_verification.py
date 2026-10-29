"""Load evidence must detect lost work, wrong retries and tenant boundary drift."""

from datetime import datetime, timedelta, timezone

import pytest
import yaml

from scripts.load_worker_probe import should_fail, validate_scope
from scripts.verify_load import LoadVerification, distribution, parser, summarize


def event(job_id, tenant, attempt, start, finish, status):
    origin = datetime(2026, 1, 1, tzinfo=timezone.utc)
    return {
        "job_id": job_id,
        "tenant_id": tenant,
        "attempt": attempt,
        "status": status,
        "created_at": origin.isoformat(),
        "started_at": (origin + timedelta(seconds=start)).isoformat(),
        "finished_at": (origin + timedelta(seconds=finish)).isoformat(),
        "duration_ms": (finish - start) * 1000,
    }


def test_metrics_include_initial_wait_retry_work_and_expected_dead_letters():
    events = [
        event("a", "first", 1, 1, 3, "succeeded"),
        event("b", "second", 1, 3, 4, "queued"),
        event("b", "second", 2, 5, 6, "succeeded"),
        event("c", "second", 1, 6, 7, "dead_letter"),
    ]
    jobs = [
        {
            "task_id": "a",
            "tenant_id": "first",
            "expected_attempts": 1,
            "expected_status": "succeeded",
        },
        {
            "task_id": "b",
            "tenant_id": "second",
            "expected_attempts": 2,
            "expected_status": "succeeded",
        },
        {
            "task_id": "c",
            "tenant_id": "second",
            "expected_attempts": 1,
            "expected_status": "dead_letter",
        },
    ]
    result = summarize(events, jobs)
    assert result["tenants"]["first"]["queue"]["p50_ms"] == 1000
    assert result["tenants"]["second"]["completion"]["p50_ms"] == 6500
    assert result["tenants"]["second"]["processing"]["max_ms"] == 2000
    assert result["first_service_spread_ms"] == 2000
    assert result["drain_seconds"] == 6
    assert result["failed_attempts"] == 2
    assert result["max_consecutive_attempts"] == 3
    assert result["unexpected_terminal_errors"] == 0


@pytest.mark.parametrize("mutation", ["missing", "duplicate", "outcome", "tenant"])
def test_metrics_refuse_missing_work_duplicate_attempts_and_wrong_outcomes(mutation):
    events = [event("a", "tenant", 1, 0, 1, "succeeded")]
    jobs = [
        {
            "task_id": "a",
            "tenant_id": "tenant",
            "expected_attempts": 1,
            "expected_status": "succeeded",
        }
    ]
    if mutation == "missing":
        jobs.append({"task_id": "lost"})
    elif mutation == "duplicate":
        events.append(dict(events[0]))
    elif mutation == "outcome":
        events[0]["status"] = "failed"
    else:
        events[0]["tenant_id"] = "foreign"
    with pytest.raises(RuntimeError):
        summarize(events, jobs)


def test_percentile_uses_nearest_rank_and_rejects_empty_samples():
    assert distribution(list(range(1, 21)))["p95_ms"] == 19
    with pytest.raises(RuntimeError):
        distribution([])


def test_probe_is_scoped_to_generated_project_and_tenants():
    project = "agent-verify-" + "a" * 16
    validate_scope(project, ["load-" + "a" * 16 + "-b10-long"])
    for project, tenants in [
        ("production", ["default"]),
        (project, ["default"]),
        (project, []),
    ]:
        with pytest.raises(RuntimeError):
            validate_scope(project, tenants)
    assert should_fail("retry-0.txt", 1)
    assert not should_fail("retry-0.txt", 2)
    assert should_fail("dead-0.txt", 3)
    assert not should_fail("long-0.txt", 1)


def test_load_stack_uses_hashed_tenant_credentials_and_readonly_test_probe(tmp_path):
    run = LoadVerification(parser().parse_args(["--output-dir", str(tmp_path)]))
    config = yaml.safe_load(run.compose_file.read_text(encoding="utf-8"))
    backend = config["services"]["backend"]
    worker = config["services"]["worker"]
    assert worker["profiles"] == ["load-worker"]
    assert worker["volumes"][-1]["read_only"] is True
    assert "external" not in config["volumes"]["data"]
    credentials = backend["environment"]["APP_API_CREDENTIALS_JSON"]
    assert all(key not in credentials for key in run.keys.values())
    assert len(run.keys) == 6
    assert all(tenant.startswith("load-" + run.project[-16:]) for tenant in run.keys)
