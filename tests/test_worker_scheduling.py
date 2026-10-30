"""Tenant slices preserve batch budgets, cleanup and shutdown boundaries."""

from types import SimpleNamespace

import pytest

from app import worker
from app.config import settings


@pytest.fixture
def scheduling(monkeypatch):
    opened, closed, calls = [], [], []

    class Root:
        def for_tenant(self, tenant):
            opened.append(tenant)
            return SimpleNamespace(
                tenant_id=tenant, close=lambda: closed.append(tenant)
            )

    root = Root()
    monkeypatch.setattr(settings, "database_url", "postgresql://unit-test")
    monkeypatch.setattr(settings, "worker_tenant_ids", "tenant-a,tenant-b")
    monkeypatch.setattr(settings, "worker_metrics_port", 0)
    monkeypatch.setattr(worker, "_shutdown_requested", False)
    monkeypatch.setattr(worker, "get_store", lambda: root)
    monkeypatch.setattr(worker, "get_agent_for_tenant", lambda t: t)
    monkeypatch.setattr(worker, "close_store", lambda: closed.append("root"))
    monkeypatch.setattr(
        worker.time, "sleep", lambda _: pytest.fail("must not sleep within a batch")
    )
    return SimpleNamespace(opened=opened, closed=closed, calls=calls)


def test_quantum_interleaves_tenants_without_sleep_or_exceeding_budget(
    scheduling, monkeypatch
):
    def process(limit, **kwargs):
        scheduling.calls.append((kwargs["store"].tenant_id, limit, kwargs["worker_id"]))
        return limit

    monkeypatch.setattr(worker, "run_queued_jobs_once", process)
    assert worker.main(["--once", "--limit", "3", "--tenant-quantum", "1"]) == 0
    assert [t for t, _, _ in scheduling.calls] == ["tenant-a", "tenant-b"] * 3
    assert all(limit == 1 for _, limit, _ in scheduling.calls)
    assert (
        len({wid for tenant, _, wid in scheduling.calls if tenant == "tenant-a"}) == 1
    )
    assert scheduling.closed == scheduling.opened + ["root"]


def test_short_batch_removes_empty_tenant_and_bounds_final_slice(
    scheduling, monkeypatch
):
    def process(limit, **kwargs):
        tenant = kwargs["store"].tenant_id
        scheduling.calls.append((tenant, limit))
        return 1 if tenant == "tenant-a" else limit

    monkeypatch.setattr(worker, "run_queued_jobs_once", process)
    assert worker.main(["--once", "--limit", "3", "--tenant-quantum", "2"]) == 0
    assert scheduling.calls == [("tenant-a", 2), ("tenant-b", 2), ("tenant-b", 1)]
    assert scheduling.closed == scheduling.opened + ["root"]


def test_shutdown_between_slices_stops_claiming_and_closes_stores(
    scheduling, monkeypatch
):
    def process(limit, **kwargs):
        scheduling.calls.append(kwargs["store"].tenant_id)
        worker._shutdown_requested = True
        return 1

    monkeypatch.setattr(worker, "run_queued_jobs_once", process)
    assert worker.main(["--limit", "10", "--tenant-quantum", "1"]) == 0
    assert scheduling.calls == ["tenant-a"]
    assert scheduling.closed == ["tenant-a", "root"]


def test_slice_failure_closes_bound_and_root_stores(scheduling, monkeypatch):
    def fail(*args, **kwargs):
        raise RuntimeError("unavailable")

    monkeypatch.setattr(worker, "run_queued_jobs_once", fail)
    assert worker.main(["--once", "--tenant-quantum", "1"]) == 1
    assert scheduling.closed == ["tenant-a", "root"]


def test_zero_limit_keeps_one_housekeeping_pass_per_tenant(scheduling, monkeypatch):
    def process(limit, **kwargs):
        scheduling.calls.append((kwargs["store"].tenant_id, limit))
        return 0

    monkeypatch.setattr(worker, "run_queued_jobs_once", process)
    assert worker.main(["--once", "--limit", "0", "--tenant-quantum", "1"]) == 0
    assert scheduling.calls == [("tenant-a", 0), ("tenant-b", 0)]


@pytest.mark.parametrize("value", ["0", "-1"])
def test_quantum_must_be_positive(value):
    with pytest.raises(SystemExit):
        worker.build_parser().parse_args(["--tenant-quantum", value])
