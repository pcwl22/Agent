"""Connection pool, tenant binding, lifecycle and schema validation."""

from __future__ import annotations

import time
from contextlib import contextmanager
from typing import TYPE_CHECKING, Any

from psycopg_pool import PoolTimeout

from app.config import settings
from app.db_schema import SCHEMA_REVISION
from app.logger import get_logger
from app.ports.views import attach_aggregate_views
from app.metrics import (
    db_pool_connections_total,
    db_pool_timeouts_total,
    db_transaction_duration_seconds,
)
from app.repositories.postgres_evaluation import PostgresEvaluationRepository
from app.repositories.postgres_payload_cleanup import PostgresPayloadCleanupRepository
from app.services.exceptions import TenantNotProvisionedError

if TYPE_CHECKING:  # pragma: no cover
    from app.postgres_store import PostgresStore

logger = get_logger(__name__)


class PostgresStoreBase:
    """Connection pool, tenant binding, lifecycle and schema validation."""

    def __init__(
        self,
        database_url: str,
        *,
        pool: Any | None = None,
        validate_schema: bool = True,
        pool_min_size: int = 1,
        pool_max_size: int = 10,
        pool_timeout: float = 10.0,
        tenant_id: str = "default",
        _owns_pool: bool = True,
        _pool_owner: Any | None = None,
    ) -> None:
        if not database_url:
            raise ValueError("DATABASE_URL is required for PostgresStore")
        tenant_id = tenant_id.strip() if isinstance(tenant_id, str) else ""
        if not tenant_id:
            raise ValueError("tenant_id must be a non-empty string")
        self.database_url = database_url
        self.tenant_id = tenant_id
        self._owns_pool = _owns_pool
        self._pool_owner = _pool_owner
        # 运行时角色存在性在迁移后不变;缓存在池 owner 上,避免每次取连接都探测 pg_roles。
        self._runtime_role_exists: bool | None = None
        self._pool = pool or self._create_pool(
            min_size=pool_min_size,
            max_size=pool_max_size,
            timeout=pool_timeout,
        )
        self._evaluation_repository = PostgresEvaluationRepository(
            self._connect,
            self._append_audit_with_cursor,
        )
        self._payload_cleanup_repository = PostgresPayloadCleanupRepository(
            self._connect
        )
        if validate_schema:
            try:
                self._validate_schema()
            except Exception:
                self.close()
                raise
        attach_aggregate_views(self)

    def _create_pool(self, *, min_size: int, max_size: int, timeout: float):
        try:
            from psycopg_pool import ConnectionPool
        except ModuleNotFoundError as e:  # pragma: no cover - environment guard
            raise RuntimeError(
                "psycopg_pool is required for PostgreSQL storage. "
                "Install dependencies with: pip install -r requirements.txt"
            ) from e
        return ConnectionPool(
            conninfo=self.database_url,
            min_size=max(0, min_size),
            max_size=max(1, max_size),
            timeout=max(0.1, timeout),
            # 有界生命周期:数据库重启/网络切换后陈旧连接最长存活 30 分钟,
            # 空闲连接 5 分钟内回收,避免半开连接在池里滞留。
            max_lifetime=1800.0,
            max_idle=300.0,
            open=True,
        )

    def for_tenant(self, tenant_id: str) -> PostgresStore:
        """Return a tenant-bound view over this store's shared connection pool."""
        if self._pool is None:
            raise RuntimeError("PostgresStore is closed")
        owner = self._pool_owner or self
        owner._assert_tenant_exists(tenant_id)
        return type(self)(
            self.database_url,
            pool=self._pool,
            validate_schema=False,
            tenant_id=tenant_id,
            _owns_pool=False,
            _pool_owner=owner,
        )

    def _assert_tenant_exists(self, tenant_id: str) -> None:
        normalized = tenant_id.strip() if isinstance(tenant_id, str) else ""
        if not normalized:
            raise TenantNotProvisionedError("当前凭证所属租户尚未初始化")
        if self._pool is None:
            raise RuntimeError("PostgresStore is closed")
        owner = self._pool_owner or self
        with self._pool.connection() as conn:
            with conn.cursor() as cur:
                if self._runtime_role_available(cur, owner):
                    cur.execute(
                        "SELECT set_config('role', 'contract_agent_runtime', true), "
                        "set_config('app.tenant_id', %s, true)",
                        (normalized,),
                    )
                else:
                    cur.execute(
                        "SELECT set_config('app.tenant_id', %s, true)",
                        (normalized,),
                    )
                cur.execute(
                    "SELECT EXISTS ("
                    "SELECT 1 FROM tenants WHERE tenant_id = %s AND status = 'active'"
                    ")",
                    (normalized,),
                )
                row = cur.fetchone()
        if not row or not row[0]:
            raise TenantNotProvisionedError("当前凭证所属租户不存在或未启用")

    @staticmethod
    def _runtime_role_available(cur: Any, owner: Any) -> bool:
        """Probe and enforce the runtime role policy for all connection paths."""
        role_exists = owner._runtime_role_exists
        if role_exists is None:
            cur.execute(
                "SELECT EXISTS ("
                "SELECT 1 FROM pg_roles "
                "WHERE rolname = 'contract_agent_runtime'"
                ")"
            )
            runtime_role = cur.fetchone()
            role_exists = bool(runtime_role and runtime_role[0])
            owner._runtime_role_exists = role_exists
            if not role_exists:
                logger.warning(
                    "contract_agent_runtime 角色不存在,连接将以登录用户执行,RLS 可能不生效"
                )
        if not role_exists and settings.is_production:
            raise RuntimeError(
                "生产环境要求 contract_agent_runtime 角色存在(RLS 强制);"
                "请先执行 alembic upgrade head"
            )
        return role_exists

    @contextmanager
    def _connect(self):
        if self._pool is None:
            raise RuntimeError("PostgresStore is closed")
        started_at = time.perf_counter()
        owner = self._pool_owner or self
        try:
            with self._pool.connection() as conn:
                with conn.cursor() as cur:
                    role_exists = self._runtime_role_available(cur, owner)
                    # 设置查询超时保护,防止慢查询占用连接
                    timeout_ms = settings.database_query_timeout_seconds * 1000
                    if role_exists:
                        # set_config('role', ...) 等价 SET LOCAL ROLE;与租户上下文合并为单次往返
                        cur.execute(
                            "SELECT set_config('role', 'contract_agent_runtime', true), "
                            "set_config('app.tenant_id', %s, true), "
                            "set_config('statement_timeout', %s, true)",
                            (self.tenant_id, str(timeout_ms)),
                        )
                    else:
                        cur.execute(
                            "SELECT set_config('app.tenant_id', %s, true), "
                            "set_config('statement_timeout', %s, true)",
                            (self.tenant_id, str(timeout_ms)),
                        )
                yield conn
        except PoolTimeout:
            db_pool_timeouts_total.inc()
            raise
        finally:
            self._record_pool_metrics()
            db_transaction_duration_seconds.labels(
                operation="transaction",
                tenant_id=self.tenant_id,
            ).observe(time.perf_counter() - started_at)

    def _record_pool_metrics(self) -> None:
        pool = self._pool
        if pool is None:
            return
        try:
            stats = pool.get_stats()
            size = max(0, int(stats.get("pool_size", 0)))
            idle = max(0, int(stats.get("pool_available", 0)))
            db_pool_connections_total.labels(state="idle").set(idle)
            db_pool_connections_total.labels(state="active").set(max(0, size - idle))
        except Exception:  # noqa: BLE001
            logger.debug("读取数据库连接池指标失败", exc_info=True)

    def close(self) -> None:
        pool = self._pool
        self._pool = None
        self._pool_owner = None
        if pool is not None and self._owns_pool:
            pool.close()

    def __del__(self) -> None:  # pragma: no cover - defensive interpreter cleanup
        try:
            self.close()
        except Exception:
            pass

    def _validate_schema(self) -> None:
        try:
            with self._connect() as conn:
                with conn.cursor() as cur:
                    cur.execute("SELECT version_num FROM alembic_version")
                    row = cur.fetchone()
        except Exception as exc:  # noqa: BLE001
            raise RuntimeError(
                "PostgreSQL schema is not migrated; run: alembic upgrade head"
            ) from exc
        if not row or row[0] != SCHEMA_REVISION:
            actual = row[0] if row else "missing"
            raise RuntimeError(
                f"PostgreSQL schema revision {actual!r} is not supported; "
                "run: alembic upgrade head"
            )
