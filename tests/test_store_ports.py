"""Contract tests for the persistence ports.

`app/ports` is the seam between the service layer and the storage adapters. These
tests fail when an adapter drifts away from the protocol it claims to implement,
which keeps `store: ReportStore`-style annotations honest without mypy.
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
from app.postgres_store import PostgresStore
from app.storage import JsonReportStore


def _protocol_methods(proto: type) -> list[str]:
    names = getattr(proto, "__protocol_attrs__", None)
    if names is None:  # pragma: no cover - Python < 3.12 fallback
        names = [name for name in dir(proto) if not name.startswith("_")]
    return sorted(name for name in names if not name.startswith("_"))


def _missing(adapter: type, proto: type) -> list[str]:
    return [
        name
        for name in _protocol_methods(proto)
        if not callable(getattr(adapter, name, None))
    ]


def test_postgres_store_satisfies_persistence_ports():
    for proto in (TenantStore, AuditStore, ReportStore, WorkQueueStore, RuleStore):
        missing = _missing(PostgresStore, proto)
        assert not missing, f"PostgresStore is missing {proto.__name__} methods: {missing}"


def test_local_stores_satisfy_report_and_queue_ports():
    from app.storage import InMemoryStore

    for adapter in (JsonReportStore, InMemoryStore):
        for proto in (ReportStore, PagedReportStore, AuditStore, WorkQueueStore):
            assert _missing(adapter, proto) == [], f"{adapter.__name__} / {proto.__name__}"


def test_port_check_is_not_vacuous():
    class NotAStore:
        pass

    assert "save_report" in _missing(NotAStore, ReportStore)
    assert "for_tenant" in _missing(NotAStore, TenantStore)


def test_protocols_are_runtime_checkable():
    # isinstance() on the protocols is what adapter code can use at runtime.
    from app.storage import InMemoryStore

    assert isinstance(JsonReportStore.__new__(JsonReportStore), ReportStore) is True
    assert isinstance(InMemoryStore(), ReportStore) is True
