"""Contract tests for the persistence ports.

`app/ports` is the seam between the service layer and the storage adapters. These
tests fail when an adapter (or one of its aggregate views) drifts away from the
protocol it claims to implement, which keeps service annotations honest without
mypy.
"""
from __future__ import annotations

from app.ports import (
    AuditStore,
    PagedReportStore,
    ReportStore,
    RuleStore,
    TenantStore,
    WorkQueueStore,
)
from app.ports.views import attach_aggregate_views
from app.postgres_store import PostgresStore
from app.storage import InMemoryStore, JsonReportStore


def _protocol_methods(proto: type) -> list[str]:
    names = getattr(proto, "__protocol_attrs__", None)
    if names is None:  # pragma: no cover - Python < 3.12 fallback
        names = [name for name in dir(proto) if not name.startswith("_")]
    return sorted(name for name in names if not name.startswith("_"))


def _missing(adapter: object, proto: type) -> list[str]:
    return [
        name
        for name in _protocol_methods(proto)
        if not callable(getattr(adapter, name, None))
    ]


def test_postgres_views_satisfy_persistence_ports():
    # Views resolve the private implementations, so no pool or database is needed.
    store = attach_aggregate_views(object.__new__(PostgresStore))

    assert _missing(store, TenantStore) == []
    assert _missing(store.views.audit, AuditStore) == []
    assert _missing(store.views.reports, PagedReportStore) == []
    assert _missing(store.views.jobs, WorkQueueStore) == []
    assert _missing(store.views.rules, RuleStore) == []


def test_local_store_views_satisfy_persistence_ports(tmp_path):
    for store in (InMemoryStore(), JsonReportStore(tmp_path / "reports")):
        assert _missing(store.views.reports, PagedReportStore) == [], type(store).__name__
        assert _missing(store.views.audit, AuditStore) == [], type(store).__name__
        assert _missing(store.views.jobs, WorkQueueStore) == [], type(store).__name__


def test_port_check_is_not_vacuous():
    class NotAStore:
        pass

    assert "save_report" in _missing(NotAStore, ReportStore)
    assert "for_tenant" in _missing(NotAStore, TenantStore)


def test_protocols_are_runtime_checkable():
    # Protocol isinstance uses the class dict, so it applies to the adapter (which
    # declares for_tenant/close) but not to the dynamic AggregateView; views are
    # checked with _missing() instead.
    assert isinstance(object.__new__(PostgresStore), TenantStore) is True

    class NotAStore:
        pass

    assert isinstance(NotAStore(), TenantStore) is False
