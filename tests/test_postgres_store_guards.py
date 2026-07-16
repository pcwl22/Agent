"""Unit contracts for PostgreSQL safety guards that do not need a live database."""
from __future__ import annotations

import pytest

from app.config import settings
from app.postgres_store import PostgresStore, _RuleStateConflict


class _Cursor:
    def __init__(self, role_exists: bool, tenant_exists: bool = True):
        self.role_exists = role_exists
        self.tenant_exists = tenant_exists
        self.calls: list[tuple[str, object]] = []
        self._row = None

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def execute(self, sql, params=()):
        self.calls.append((sql, params))
        if "FROM pg_roles" in sql:
            self._row = (self.role_exists,)
        elif "FROM tenants" in sql:
            self._row = (self.tenant_exists,)

    def fetchone(self):
        row, self._row = self._row, None
        return row

    def fetchall(self):
        return []


class _Connection:
    def __init__(self, cursor):
        self.cursor_value = cursor

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def cursor(self):
        return self.cursor_value


class _Pool:
    def __init__(self, cursor):
        self.connection_value = _Connection(cursor)

    def connection(self):
        return self.connection_value


def _store(cursor) -> PostgresStore:
    store = PostgresStore.__new__(PostgresStore)
    store._pool = _Pool(cursor)
    store._pool_owner = None
    store._runtime_role_exists = None
    store.tenant_id = "tenant-a"
    return store


def test_assert_tenant_exists_degrades_without_runtime_role_in_nonproduction(monkeypatch):
    monkeypatch.setattr(settings, "app_environment", "development")
    cursor = _Cursor(role_exists=False)
    store = _store(cursor)

    store._assert_tenant_exists("tenant-a")

    assert store._runtime_role_exists is False
    assert sum("FROM pg_roles" in sql for sql, _ in cursor.calls) == 1
    assert not any("set_config('role'" in sql for sql, _ in cursor.calls)


def test_assert_tenant_exists_fails_closed_without_runtime_role_in_production(monkeypatch):
    monkeypatch.setattr(settings, "app_environment", "production")
    cursor = _Cursor(role_exists=False)
    store = _store(cursor)

    with pytest.raises(RuntimeError, match="contract_agent_runtime"):
        store._assert_tenant_exists("tenant-a")


def test_version_insert_rejects_existing_id_with_different_payload():
    class VersionCursor:
        def __init__(self):
            self.rows = [None, ({"version_id": "v1", "payload": "old"},)]

        def execute(self, *_args):
            return None

        def fetchone(self):
            return self.rows.pop(0)

    version = {"version_id": "v1", "created_at": "now", "payload": "new"}
    with pytest.raises(_RuleStateConflict):
        PostgresStore._insert_rule_version_idempotently(VersionCursor(), version)
