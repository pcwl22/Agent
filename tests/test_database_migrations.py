"""SDD/TDD coverage for Alembic-managed PostgreSQL and connection pooling."""
from __future__ import annotations

import os
import uuid

import pytest


_MIGRATION_DATABASE_URL: str | None = None


TENANT_TABLES = (
    "tenants",
    "reports",
    "review_jobs",
    "audit_logs",
    "real_eval_samples",
    "rule_candidates",
    "evaluation_runs",
    "rule_runtime_state",
    "rule_versions",
    "iteration_runs",
    "iteration_events",
    "iteration_approvals",
)


def _database_url() -> str:
    if _MIGRATION_DATABASE_URL:
        return _MIGRATION_DATABASE_URL
    value = os.getenv("TEST_DATABASE_URL")
    if not value:
        pytest.skip("Set TEST_DATABASE_URL to run PostgreSQL migration tests")
    return value


@pytest.fixture(scope="module", autouse=True)
def isolated_migration_database():
    """Run destructive downgrade/upgrade tests in a fresh disposable database."""
    base_url = os.getenv("TEST_DATABASE_URL")
    if not base_url:
        yield
        return

    import psycopg
    from psycopg import sql
    from sqlalchemy.engine import make_url

    database_name = f"contract_agent_migration_{uuid.uuid4().hex[:12]}"
    if not database_name.startswith("contract_agent_migration_"):
        raise RuntimeError("refusing to create an unsafe migration test database")
    parsed = make_url(base_url)
    admin_url = parsed.set(database="postgres").render_as_string(hide_password=False)
    isolated_url = parsed.set(database=database_name).render_as_string(hide_password=False)

    with psycopg.connect(admin_url, autocommit=True) as conn:
        conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(database_name)))

    global _MIGRATION_DATABASE_URL
    _MIGRATION_DATABASE_URL = isolated_url
    # migrations/env.py 里 DATABASE_URL 环境变量优先于 Config 注入的 sqlalchemy.url;
    # 不接管它的话,本模块的 downgrade/upgrade 会打到主库上(曾把主库降级到 0005,
    # 连锁炸掉所有 Postgres fixture),测试自己的隔离库反而从未被迁移。
    original_env_url = os.environ.get("DATABASE_URL")
    os.environ["DATABASE_URL"] = isolated_url
    try:
        yield
    finally:
        _MIGRATION_DATABASE_URL = None
        if original_env_url is None:
            os.environ.pop("DATABASE_URL", None)
        else:
            os.environ["DATABASE_URL"] = original_env_url
        with psycopg.connect(admin_url, autocommit=True) as conn:
            conn.execute(
                "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                "WHERE datname = %s AND pid <> pg_backend_pid()",
                (database_name,),
            )
            conn.execute(sql.SQL("DROP DATABASE {}").format(sql.Identifier(database_name)))


def test_alembic_upgrade_records_current_revision():
    from alembic import command
    from alembic.config import Config
    import psycopg

    from app.db_schema import SCHEMA_REVISION

    database_url = _database_url()
    config = Config("alembic.ini")
    config.set_main_option("sqlalchemy.url", database_url)
    command.upgrade(config, "head")

    with psycopg.connect(database_url) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT version_num FROM alembic_version")
            assert cur.fetchone()[0] == SCHEMA_REVISION


def test_reports_cursor_index_matches_tenant_scoped_query():
    from alembic import command
    from alembic.config import Config
    import psycopg

    database_url = _database_url()
    config = Config("alembic.ini")
    config.set_main_option("sqlalchemy.url", database_url)
    command.upgrade(config, "head")

    with psycopg.connect(database_url) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT indexdef FROM pg_indexes "
                "WHERE schemaname = current_schema() AND indexname = %s",
                ("ix_reports_tenant_created_id",),
            )
            row = cur.fetchone()

    assert row is not None
    normalized = " ".join(str(row[0]).lower().split())
    assert "(tenant_id, created_at desc, report_id desc)" in normalized


def test_payload_cleanup_queue_is_tenant_isolated_and_runtime_writable():
    from alembic import command
    from alembic.config import Config
    import psycopg

    database_url = _database_url()
    config = Config("alembic.ini")
    config.set_main_option("sqlalchemy.url", database_url)
    command.upgrade(config, "head")

    with psycopg.connect(database_url) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT relrowsecurity, relforcerowsecurity "
                "FROM pg_class WHERE relname = 'job_payload_cleanups'"
            )
            assert cur.fetchone() == (True, True)
            cur.execute(
                "SELECT has_table_privilege("
                "'contract_agent_runtime', 'job_payload_cleanups', 'SELECT'), "
                "has_table_privilege("
                "'contract_agent_runtime', 'job_payload_cleanups', 'INSERT'), "
                "has_table_privilege("
                "'contract_agent_runtime', 'job_payload_cleanups', 'DELETE')"
            )
            assert cur.fetchone() == (True, True, True)


def test_runtime_role_uses_controlled_function_for_terminal_canary_cleanup():
    from alembic import command
    from alembic.config import Config
    import psycopg

    database_url = _database_url()
    config = Config("alembic.ini")
    config.set_main_option("sqlalchemy.url", database_url)
    command.upgrade(config, "head")

    with psycopg.connect(database_url) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT has_table_privilege("
                "'contract_agent_runtime', 'deployments', 'DELETE'), "
                "has_table_privilege("
                "'contract_agent_runtime', 'shadow_observations', 'DELETE'), "
                "has_function_privilege("
                "'contract_agent_runtime', 'delete_iteration_canary_records(text)', 'EXECUTE')"
            )
            assert cur.fetchone() == (False, False, True)


def test_rule_runtime_scope_is_unique_per_tenant():
    from alembic import command
    from alembic.config import Config
    import psycopg
    import uuid

    database_url = _database_url()
    config = Config("alembic.ini")
    config.set_main_option("sqlalchemy.url", database_url)
    command.upgrade(config, "head")

    suffix = uuid.uuid4().hex[:12]
    tenant_ids = (f"rule-ready-a-{suffix}", f"rule-ready-b-{suffix}")
    try:
        with psycopg.connect(database_url) as conn:
            with conn.cursor() as cur:
                for tenant_id in tenant_ids:
                    cur.execute(
                        "INSERT INTO tenants (tenant_id, display_name) VALUES (%s, %s)",
                        (tenant_id, tenant_id),
                    )
                    cur.execute(
                        "INSERT INTO rule_runtime_state "
                        "(tenant_id, scope, revision, payload) "
                        "VALUES (%s, 'default', 1, jsonb_build_object('rules', jsonb_build_array()))",
                        (tenant_id,),
                    )
                cur.execute(
                    "SELECT tenant_id FROM rule_runtime_state "
                    "WHERE tenant_id = ANY(%s) AND scope = 'default' ORDER BY tenant_id",
                    (list(tenant_ids),),
                )
                assert [row[0] for row in cur.fetchall()] == sorted(tenant_ids)
    finally:
        with psycopg.connect(database_url) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "DELETE FROM rule_runtime_state WHERE tenant_id = ANY(%s)",
                    (list(tenant_ids),),
                )
                cur.execute("DELETE FROM tenants WHERE tenant_id = ANY(%s)", (list(tenant_ids),))


def test_rule_candidate_primary_key_is_tenant_local():
    from alembic import command
    from alembic.config import Config
    import psycopg

    database_url = _database_url()
    config = Config("alembic.ini")
    config.set_main_option("sqlalchemy.url", database_url)
    command.upgrade(config, "head")

    with psycopg.connect(database_url) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT a.attname FROM pg_constraint c "
                "JOIN unnest(c.conkey) WITH ORDINALITY AS key(attnum, ord) ON true "
                "JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = key.attnum "
                "WHERE c.conrelid = 'rule_candidates'::regclass AND c.contype = 'p' "
                "ORDER BY key.ord"
            )
            assert [row[0] for row in cur.fetchall()] == ["tenant_id", "candidate_id"]


def test_tenant_rls_migration_backfills_legacy_rows_and_secures_runtime_role():
    """The 0005 -> 0006 migration must adopt legacy data without an outage."""
    from alembic import command
    from alembic.config import Config
    import psycopg

    database_url = _database_url()
    config = Config("alembic.ini")
    config.set_main_option("sqlalchemy.url", database_url)
    command.downgrade(config, "20260710_0005")

    marker = "migration-tenant-0006"
    with psycopg.connect(database_url) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO reports "
                "(report_id, contract_name, contract_type, created_at, summary, payload) "
                "VALUES (%s, 'legacy', 'other', now(), '{}'::jsonb, '{}'::jsonb) "
                "ON CONFLICT (report_id) DO NOTHING",
                (marker,),
            )
            cur.execute(
                "INSERT INTO review_jobs (job_id, status, filename, created_at, updated_at) "
                "VALUES (%s, 'queued', 'legacy.txt', now(), now()) "
                "ON CONFLICT (job_id) DO NOTHING",
                (marker,),
            )
            cur.execute(
                "INSERT INTO audit_logs (action, resource_type, resource_id) "
                "VALUES ('migration-test', 'tenant', %s)",
                (marker,),
            )
            cur.execute(
                "INSERT INTO real_eval_samples (sample_id, payload, created_at) "
                "VALUES (%s, '{}'::jsonb, now()) ON CONFLICT (sample_id) DO NOTHING",
                (marker,),
            )
            cur.execute(
                "INSERT INTO rule_candidates (candidate_id, status, payload, created_at) "
                "VALUES (%s, 'pending', '{}'::jsonb, now()) ON CONFLICT (candidate_id) DO NOTHING",
                (marker,),
            )
            cur.execute(
                "INSERT INTO evaluation_runs (payload, created_at) "
                "VALUES (jsonb_build_object('marker', %s::text), now())",
                (marker,),
            )
            cur.execute(
                "INSERT INTO rule_runtime_state (scope, revision, payload) "
                "VALUES (%s, 1, '{}'::jsonb) ON CONFLICT (scope) DO NOTHING",
                (marker,),
            )
            cur.execute(
                "INSERT INTO rule_versions (version_id, payload, created_at) "
                "VALUES (%s, '{}'::jsonb, now()) ON CONFLICT (version_id) DO NOTHING",
                (marker,),
            )
            cur.execute(
                "INSERT INTO iteration_runs "
                "(iteration_id, candidate_id, mode, status, baseline_revision, payload, created_at, updated_at) "
                "VALUES (%s, %s, 'shadow', 'created', 1, '{}'::jsonb, now(), now()) "
                "ON CONFLICT (iteration_id) DO NOTHING",
                (marker, marker),
            )
            cur.execute(
                "INSERT INTO iteration_events (iteration_id, event_type) "
                "VALUES (%s, 'migration-test')",
                (marker,),
            )
            cur.execute(
                "INSERT INTO iteration_approvals (iteration_id, actor_id, artifact_sha256) "
                "VALUES (%s, 'migration-test', %s) ON CONFLICT DO NOTHING",
                (marker, marker),
            )
        conn.commit()

    command.upgrade(config, "20260710_0006")

    with psycopg.connect(database_url) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT table_name FROM information_schema.columns "
                "WHERE table_schema = 'public' AND column_name = 'tenant_id'"
            )
            tenant_columns = {row[0] for row in cur.fetchall()}
            assert set(TENANT_TABLES) <= tenant_columns

            for table_name in TENANT_TABLES:
                cur.execute(
                    "SELECT is_nullable FROM information_schema.columns "
                    "WHERE table_schema = 'public' AND table_name = %s AND column_name = 'tenant_id'",
                    (table_name,),
                )
                assert cur.fetchone()[0] == "NO"

            for table_name in TENANT_TABLES[1:]:
                cur.execute(
                    "SELECT column_default FROM information_schema.columns "
                    "WHERE table_schema = 'public' AND table_name = %s AND column_name = 'tenant_id'",
                    (table_name,),
                )
                assert "current_setting('app.tenant_id'::text, true)" in cur.fetchone()[0]

            for table_name, id_column in (
                ("reports", "report_id"),
                ("review_jobs", "job_id"),
                ("audit_logs", "resource_id"),
                ("real_eval_samples", "sample_id"),
                ("rule_candidates", "candidate_id"),
                ("evaluation_runs", "payload->>'marker'"),
                ("rule_runtime_state", "scope"),
                ("rule_versions", "version_id"),
                ("iteration_runs", "iteration_id"),
                ("iteration_events", "iteration_id"),
                ("iteration_approvals", "iteration_id"),
            ):
                cur.execute(
                    f"SELECT tenant_id FROM {table_name} WHERE {id_column} = %s LIMIT 1",
                    (marker,),
                )
                assert cur.fetchone()[0] == "default"

            cur.execute(
                "SELECT relname, relrowsecurity, relforcerowsecurity FROM pg_class "
                "WHERE relnamespace = 'public'::regnamespace AND relname = ANY(%s)",
                (list(TENANT_TABLES),),
            )
            rls_state = {name: (enabled, forced) for name, enabled, forced in cur.fetchall()}
            assert rls_state == {name: (True, True) for name in TENANT_TABLES}

            cur.execute(
                "SELECT tablename, qual, with_check FROM pg_policies "
                "WHERE schemaname = 'public' AND policyname = 'tenant_isolation'"
            )
            policies = {row[0]: (row[1], row[2]) for row in cur.fetchall()}
            assert set(policies) == set(TENANT_TABLES)
            assert all(
                "current_setting('app.tenant_id'::text, true)" in qual
                and "current_setting('app.tenant_id'::text, true)" in with_check
                for qual, with_check in policies.values()
            )

            cur.execute(
                "SELECT rolcanlogin, rolsuper, rolbypassrls FROM pg_roles "
                "WHERE rolname = 'contract_agent_runtime'"
            )
            assert cur.fetchone() == (False, False, False)
            cur.execute(
                "SELECT has_table_privilege("
                "'contract_agent_runtime', 'reports', 'SELECT,INSERT,UPDATE,DELETE')"
            )
            assert cur.fetchone()[0] is True
            cur.execute(
                "SELECT has_table_privilege("
                "'contract_agent_runtime', 'tenants', 'INSERT,UPDATE,DELETE')"
            )
            assert cur.fetchone()[0] is False
            cur.execute(
                "SELECT has_table_privilege("
                "'contract_agent_runtime', 'alembic_version', 'UPDATE')"
            )
            assert cur.fetchone()[0] is False
            cur.execute(
                "SELECT has_sequence_privilege("
                "'contract_agent_runtime', 'audit_logs_id_seq', 'USAGE,SELECT,UPDATE')"
            )
            assert cur.fetchone()[0] is True

            cur.execute("SET ROLE contract_agent_runtime")
            cur.execute("SELECT set_config('app.tenant_id', 'default', false)")
            cur.execute("SELECT count(*) FROM reports WHERE report_id = %s", (marker,))
            assert cur.fetchone()[0] == 1
            cur.execute("SELECT set_config('app.tenant_id', 'another-tenant', false)")
            cur.execute("SELECT count(*) FROM reports WHERE report_id = %s", (marker,))
            assert cur.fetchone()[0] == 0
            cur.execute("RESET ROLE")

            cur.execute(
                "SELECT indexdef FROM pg_indexes "
                "WHERE schemaname = 'public' AND indexname = 'ux_review_jobs_idempotency'"
            )
            assert "(tenant_id, idempotency_scope, idempotency_key_hash)" in cur.fetchone()[0]

            # The integration database is shared by the remaining PostgreSQL
            # tests. Remove migration fixtures in FK-safe order so synthetic
            # payloads can never leak into store/evaluation tests.
            cur.execute("SELECT set_config('app.tenant_id', 'default', false)")
            for statement in (
                "DELETE FROM iteration_approvals WHERE iteration_id = %s",
                "DELETE FROM iteration_events WHERE iteration_id = %s",
                "DELETE FROM iteration_runs WHERE iteration_id = %s",
                "DELETE FROM rule_versions WHERE version_id = %s",
                "DELETE FROM rule_runtime_state WHERE scope = %s",
                "DELETE FROM evaluation_runs WHERE payload->>'marker' = %s",
                "DELETE FROM rule_candidates WHERE candidate_id = %s",
                "DELETE FROM real_eval_samples WHERE sample_id = %s",
                "DELETE FROM audit_logs WHERE resource_id = %s",
                "DELETE FROM review_jobs WHERE job_id = %s",
                "DELETE FROM reports WHERE report_id = %s",
            ):
                cur.execute(statement, (marker,))

    # Keep later integration tests at the current application schema head.
    command.upgrade(config, "head")


def test_audit_chain_migration_backfills_without_losing_legacy_events():
    from alembic import command
    from alembic.config import Config
    import psycopg

    database_url = _database_url()
    config = Config("alembic.ini")
    config.set_main_option("sqlalchemy.url", database_url)
    command.downgrade(config, "20260710_0006")

    tenant_id = "tenant-audit-migration"
    marker = "audit-chain-legacy-marker"
    with psycopg.connect(database_url) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT set_config('app.tenant_id', %s, true)",
                (tenant_id,),
            )
            cur.execute(
                "INSERT INTO tenants (tenant_id, display_name) VALUES (%s, %s) "
                "ON CONFLICT (tenant_id) DO NOTHING",
                (tenant_id, tenant_id),
            )
            cur.execute(
                "INSERT INTO audit_logs "
                "(tenant_id, action, resource_type, resource_id, detail) "
                "SELECT %s, 'migration.legacy', 'audit', %s, '{}'::jsonb "
                "WHERE NOT EXISTS ("
                "SELECT 1 FROM audit_logs WHERE tenant_id = %s AND resource_id = %s"
                ")",
                (tenant_id, marker, tenant_id, marker),
            )
            cur.execute("SELECT count(*) FROM audit_logs")
            before_count = cur.fetchone()[0]
            assert before_count >= 1

    command.upgrade(config, "20260710_0007")

    with psycopg.connect(database_url) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT set_config('app.tenant_id', %s, true)",
                (tenant_id,),
            )
            cur.execute("SELECT count(*) FROM audit_logs")
            assert cur.fetchone()[0] == before_count
            cur.execute(
                "SELECT tenant_sequence, prev_hash, event_hash "
                "FROM audit_logs WHERE tenant_id = %s ORDER BY tenant_sequence",
                (tenant_id,),
            )
            rows = cur.fetchall()
            assert rows
            assert [row[0] for row in rows] == list(range(1, len(rows) + 1))
            assert all(len(row[1]) == len(row[2]) == 64 for row in rows)
            assert all(rows[index][1] == rows[index - 1][2] for index in range(1, len(rows)))
            cur.execute(
                "SELECT last_sequence, last_event_hash FROM audit_chain_heads "
                "WHERE tenant_id = %s",
                (tenant_id,),
            )
            assert cur.fetchone() == (rows[-1][0], rows[-1][2])
            cur.execute(
                "SELECT extname FROM pg_extension WHERE extname = 'pgcrypto'"
            )
            assert cur.fetchone() == ("pgcrypto",)
            cur.execute(
                "SELECT prosecdef FROM pg_proc "
                "WHERE oid = 'append_audit_event(text,text,text,jsonb,text,text,text,text,text)'::regprocedure"
            )
            assert cur.fetchone() == (True,)
            cur.execute(
                "SELECT has_table_privilege("
                "'contract_agent_runtime', 'audit_logs', 'SELECT'), "
                "has_table_privilege("
                "'contract_agent_runtime', 'audit_logs', 'INSERT,UPDATE,DELETE,TRUNCATE'), "
                "has_table_privilege("
                "'contract_agent_runtime', 'audit_chain_heads', 'SELECT'), "
                "has_function_privilege("
                "'contract_agent_runtime', "
                "'append_audit_event(text,text,text,jsonb,text,text,text,text,text)', "
                "'EXECUTE')"
            )
            assert cur.fetchone() == (True, False, True, True)

    # Later integration tests construct PostgresStore at the application head.
    command.upgrade(config, "head")


def test_postgres_store_reuses_and_closes_injected_pool():
    class Cursor:
        sql = ""

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def execute(self, _sql, _params=()):
            self.sql = str(_sql)
            return None

        def fetchone(self):
            return ("FROM tenants" in self.sql,)

    class Connection:
        def cursor(self):
            return Cursor()

    from app.postgres_store import PostgresStore

    class FakeConnectionContext:
        def __enter__(self):
            return Connection()

        def __exit__(self, *_args):
            return False

    class FakePool:
        def __init__(self):
            self.connection_calls = 0
            self.closed = False

        def connection(self):
            self.connection_calls += 1
            return FakeConnectionContext()

        def close(self):
            self.closed = True

    pool = FakePool()
    store = PostgresStore("postgresql://unused", pool=pool, validate_schema=False)

    with store._connect():
        pass
    with store._connect():
        pass
    store.close()

    assert pool.connection_calls == 2
    assert pool.closed is True


def test_tenant_store_shares_pool_and_does_not_close_pool_owner():
    from app.postgres_store import PostgresStore

    class Cursor:
        sql = ""

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def execute(self, _sql, _params=()):
            self.sql = str(_sql)
            return None

        def fetchone(self):
            return ("FROM tenants" in self.sql,)

    class Connection:
        def cursor(self):
            return Cursor()

    class ConnectionContext:
        def __enter__(self):
            return Connection()

        def __exit__(self, *_args):
            return False

    class Pool:
        def __init__(self):
            self.close_calls = 0

        def connection(self):
            return ConnectionContext()

        def close(self):
            self.close_calls += 1

    pool = Pool()
    owner = PostgresStore("postgresql://unused", pool=pool, validate_schema=False)
    tenant = owner.for_tenant("tenant-a")

    assert tenant.tenant_id == "tenant-a"
    assert tenant._pool is owner._pool
    tenant.close()
    assert pool.close_calls == 0

    owner.close()
    assert pool.close_calls == 1


def test_tenant_store_keeps_temporary_pool_owner_alive():
    import gc

    from app.postgres_store import PostgresStore

    class Cursor:
        sql = ""

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def execute(self, _sql, _params=()):
            self.sql = str(_sql)
            return None

        def fetchone(self):
            return ("FROM tenants" in self.sql,)

    class Connection:
        def cursor(self):
            return Cursor()

    class ConnectionContext:
        def __enter__(self):
            return Connection()

        def __exit__(self, *_args):
            return False

    class Pool:
        def __init__(self):
            self.closed = False

        def connection(self):
            if self.closed:
                raise RuntimeError("pool is closed")
            return ConnectionContext()

        def close(self):
            self.closed = True

    pool = Pool()
    tenant = PostgresStore(
        "postgresql://unused",
        pool=pool,
        validate_schema=False,
    ).for_tenant("tenant-a")

    gc.collect()

    with tenant._connect():
        pass
    assert pool.closed is False
    tenant.close()


def test_tenant_store_sets_role_and_transaction_local_tenant_context():
    from app.postgres_store import PostgresStore

    calls: list[tuple[str, tuple[object, ...]]] = []

    class Cursor:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def execute(self, sql, params=()):
            calls.append((" ".join(sql.split()), tuple(params)))

        def fetchone(self):
            return (True,)

    class Connection:
        def cursor(self):
            return Cursor()

    class ConnectionContext:
        def __enter__(self):
            return Connection()

        def __exit__(self, *_args):
            return False

    class Pool:
        def connection(self):
            return ConnectionContext()

        def close(self):
            return None

    store = PostgresStore(
        "postgresql://unused",
        pool=Pool(),
        validate_schema=False,
        tenant_id="tenant-b",
    )

    with store._connect():
        pass

    assert calls == [
        (
            "SELECT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'contract_agent_runtime')",
            (),
        ),
        (
            "SELECT set_config('role', 'contract_agent_runtime', true), "
            "set_config('app.tenant_id', %s, true), "
            "set_config('statement_timeout', %s, true)",
            ("tenant-b", "30000"),
        ),
    ]

    # 角色存在性在迁移后不变:第二次取连接不再探测 pg_roles,只做单往返 SET
    with store._connect():
        pass

    assert calls[2:] == [
        (
            "SELECT set_config('role', 'contract_agent_runtime', true), "
            "set_config('app.tenant_id', %s, true), "
            "set_config('statement_timeout', %s, true)",
            ("tenant-b", "30000"),
        ),
    ]


def test_postgres_store_rejects_unmigrated_schema(monkeypatch):
    from app.postgres_store import PostgresStore

    class Cursor:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def execute(self, _sql, _params=()):
            return None

        def fetchone(self):
            return None

    class Connection:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def cursor(self):
            return Cursor()

    class Pool:
        def connection(self):
            return Connection()

        def close(self):
            return None

    with pytest.raises(RuntimeError, match="alembic upgrade head"):
        PostgresStore("postgresql://unused", pool=Pool(), validate_schema=True)
