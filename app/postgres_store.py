"""PostgreSQL-backed platform store.

Uses psycopg 3, psycopg_pool, and JSONB payloads. Schema changes are owned by
Alembic migrations; this store validates the active database revision.
"""
from __future__ import annotations

import hashlib
import json
import time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from typing import Any

from psycopg_pool import PoolTimeout

from app.config import settings
from app.contract_records import AgentExecutionRecord, ContractRecord
from app.db_schema import SCHEMA_REVISION
from app.logger import get_logger
from app.metrics import (
    db_pool_connections_total,
    db_pool_timeouts_total,
    db_transaction_duration_seconds,
)
from app.models import AuditLogEntry, ReviewJob, ReviewReport
from app.pagination import decode_cursor, encode_cursor
from app.repositories.postgres_evaluation import PostgresEvaluationRepository
from app.repositories.postgres_payload_cleanup import PostgresPayloadCleanupRepository
from app.rule_artifacts import verify_rule_version_artifact
from app.services.exceptions import ConflictError, TenantNotProvisionedError

logger = get_logger(__name__)


class _RuleStateConflict(RuntimeError):
    pass


class AuditWriteError(RuntimeError):
    """A compliance audit could not be appended to the governing transaction."""


class PostgresStore:
    """Persistent store for reports, async jobs, and audit logs."""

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
        self._payload_cleanup_repository = PostgresPayloadCleanupRepository(self._connect)
        if validate_schema:
            try:
                self._validate_schema()
            except Exception:
                self.close()
                raise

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

    def create_contract(self, contract: ContractRecord) -> None:
        if contract.tenant_id != self.tenant_id:
            raise ValueError("contract tenant mismatch")
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO contracts (contract_id, tenant_id, user_id, filename, "
                    "contract_type, status, file_path, sha256, created_at) "
                    "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
                    (
                        contract.contract_id, contract.tenant_id, contract.user_id,
                        contract.filename, contract.contract_type, contract.status,
                        contract.file_path, contract.sha256, contract.created_at,
                    ),
                )

    def get_contract(self, contract_id: str) -> ContractRecord | None:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT contract_id, tenant_id, user_id, filename, contract_type, "
                    "status, file_path, sha256, created_at FROM contracts WHERE contract_id = %s",
                    (contract_id,),
                )
                row = cur.fetchone()
        return ContractRecord.model_validate(dict(zip(ContractRecord.model_fields, row))) if row else None

    def link_contract_task(self, contract_id: str, task_id: str) -> None:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO contract_task_links (task_id, tenant_id, contract_id) "
                    "VALUES (%s, %s, %s)",
                    (task_id, self.tenant_id, contract_id),
                )

    def get_contract_for_task(self, task_id: str) -> str | None:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT contract_id FROM contract_task_links WHERE task_id = %s",
                    (task_id,),
                )
                row = cur.fetchone()
        return str(row[0]) if row else None

    def list_contracts(self, *, limit: int = 100, cursor: str | None = None) -> dict[str, Any]:
        page_limit = max(1, min(int(limit), 200))
        position = decode_cursor(cursor)
        query = """
            SELECT c.contract_id, c.filename, c.contract_type,
                CASE WHEN latest.status = 'succeeded' THEN 'completed'
                     WHEN latest.status IN ('queued', 'running') THEN 'reviewing'
                     WHEN latest.status IN ('failed', 'dead_letter') THEN 'failed'
                     ELSE c.status END,
                c.created_at, latest.job_id, latest.status, latest.report_id
            FROM contracts c
            LEFT JOIN LATERAL (
                SELECT j.job_id, j.status, j.report_id
                FROM contract_task_links l JOIN review_jobs j
                    ON j.job_id = l.task_id AND j.tenant_id = l.tenant_id
                WHERE l.contract_id = c.contract_id AND l.tenant_id = c.tenant_id
                ORDER BY j.created_at DESC, j.job_id DESC LIMIT 1
            ) latest ON true
        """
        params: list[Any] = []
        if position is not None:
            query += " WHERE (c.created_at, c.contract_id) < (%s::timestamptz, %s)"
            params.extend(position)
        query += " ORDER BY c.created_at DESC, c.contract_id DESC LIMIT %s"
        params.append(page_limit + 1)
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(query, tuple(params))
                rows = cur.fetchall()
        visible = rows[:page_limit]
        return {
            "items": [
                dict(zip(("contract_id", "filename", "contract_type", "status", "created_at", "latest_task_id", "task_status", "report_id"), row))
                for row in visible
            ],
            "next_cursor": (
                encode_cursor(visible[-1][4].isoformat(), visible[-1][0])
                if len(rows) > page_limit else None
            ),
            "has_more": len(rows) > page_limit,
        }

    def get_latest_contract_task(self, contract_id: str) -> ReviewJob | None:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute("""
                    SELECT j.job_id FROM contract_task_links l JOIN review_jobs j
                        ON j.job_id = l.task_id AND j.tenant_id = l.tenant_id
                    WHERE l.contract_id = %s
                    ORDER BY j.created_at DESC, j.job_id DESC LIMIT 1
                """, (contract_id,))
                row = cur.fetchone()
        return self.get_job(row[0]) if row else None

    def save_agent_execution(self, record: AgentExecutionRecord) -> None:
        if record.tenant_id != self.tenant_id:
            raise ValueError("execution tenant mismatch")
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO agent_executions (execution_id, tenant_id, contract_id, "
                    "task_id, agent_name, input_summary, output_summary, status, "
                    "duration_ms, error, created_at) "
                    "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                    tuple(record.model_dump().values()),
                )

    def list_agent_executions(self, task_id: str) -> list[AgentExecutionRecord]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT execution_id, tenant_id, contract_id, task_id, agent_name, "
                    "input_summary, output_summary, status, duration_ms, error, created_at "
                    "FROM agent_executions WHERE task_id = %s ORDER BY created_at, execution_id",
                    (task_id,),
                )
                rows = cur.fetchall()
        return [
            AgentExecutionRecord.model_validate(dict(zip(AgentExecutionRecord.model_fields, row)))
            for row in rows
        ]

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

    def login_rate_limit_retry_after(
        self,
        key: str,
        *,
        window_seconds: int,
    ) -> int | None:
        """Read a process-independent pre-authentication failure budget."""
        now = datetime.now(timezone.utc)
        window = timedelta(seconds=max(1, int(window_seconds)))
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT blocked_until, window_started_at "
                    "FROM login_rate_limits WHERE limiter_key = %s",
                    (key,),
                )
                row = cur.fetchone()
                if row is None:
                    return None
                blocked_until, window_started_at = row
                if blocked_until is not None and blocked_until > now:
                    return max(1, int((blocked_until - now).total_seconds() + 0.999))
                if window_started_at <= now - window:
                    cur.execute(
                        "DELETE FROM login_rate_limits WHERE limiter_key = %s",
                        (key,),
                    )
                return None

    def login_rate_limit_record_failure(
        self,
        key: str,
        *,
        max_failures: int,
        window_seconds: int,
        block_seconds: int,
    ) -> None:
        """Atomically increment a shared login failure budget."""
        now = datetime.now(timezone.utc)
        window = timedelta(seconds=max(1, int(window_seconds)))
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO login_rate_limits (limiter_key, failure_count) "
                    "VALUES (%s, 0) ON CONFLICT (limiter_key) DO NOTHING",
                    (key,),
                )
                cur.execute(
                    "SELECT failure_count, window_started_at, blocked_until "
                    "FROM login_rate_limits WHERE limiter_key = %s FOR UPDATE",
                    (key,),
                )
                row = cur.fetchone()
                if row is None:
                    raise RuntimeError("login rate limit row was not created")
                failure_count, window_started_at, blocked_until = row
                if window_started_at <= now - window:
                    failure_count = 0
                    window_started_at = now
                failure_count = int(failure_count) + 1
                if failure_count >= max(1, int(max_failures)):
                    blocked_until = now + timedelta(seconds=max(1, int(block_seconds)))
                cur.execute(
                    """
                    UPDATE login_rate_limits
                    SET failure_count = %s,
                        window_started_at = %s,
                        blocked_until = %s,
                        last_seen_at = %s
                    WHERE limiter_key = %s
                    """,
                    (failure_count, window_started_at, blocked_until, now, key),
                )
                retention = max(3600, int(window_seconds) + int(block_seconds)) * 2
                cur.execute(
                    "DELETE FROM login_rate_limits "
                    "WHERE limiter_key <> %s "
                    "AND last_seen_at < now() - make_interval(secs => %s)",
                    (key, retention),
                )

    def login_rate_limit_record_success(self, key: str) -> None:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "DELETE FROM login_rate_limits WHERE limiter_key = %s",
                    (key,),
                )

    def create_auth_session(self, session_id: str, username: str, expires_at: int) -> None:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO auth_sessions (session_id, username, expires_at) "
                    "VALUES (%s, %s, to_timestamp(%s))",
                    (session_id, username, expires_at),
                )

    def revoke_auth_session(self, session_id: str) -> None:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE auth_sessions SET revoked_at = now() WHERE session_id = %s",
                    (session_id,),
                )

    def is_auth_session_active(self, session_id: str) -> bool:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT 1 FROM auth_sessions "
                    "WHERE session_id = %s AND revoked_at IS NULL AND expires_at > now()",
                    (session_id,),
                )
                return cur.fetchone() is not None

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

    def save_report(self, report: ReviewReport) -> None:
        with self._connect() as conn:
            with conn.cursor() as cur:
                self._save_report_with_cursor(cur, report)

    def save_report_with_audit(
        self,
        report: ReviewReport,
        audit: dict[str, Any],
    ) -> None:
        """Atomically create a report and append its governing audit event."""
        with self._connect() as conn:
            with conn.cursor() as cur:
                self._save_report_with_cursor(cur, report)
                self._append_audit_record_with_cursor(cur, audit)

    def _save_report_with_cursor(self, cur: Any, report: ReviewReport) -> None:
        payload = _json(report.model_dump(mode="json"))
        summary = _json(report.summary.model_dump(mode="json"))
        now = datetime.now(timezone.utc)
        cur.execute(
            """
            INSERT INTO reports (
                report_id, contract_name, contract_type,
                created_at, summary, payload, updated_at
            )
            VALUES (%s, %s, %s, %s, %s::jsonb, %s::jsonb, %s)
            ON CONFLICT (report_id) DO NOTHING
            RETURNING report_id
            """,
            (
                report.report_id,
                report.contract_name,
                report.contract_type,
                report.created_at,
                summary,
                payload,
                now,
            ),
        )
        if cur.fetchone() is None:
            raise ConflictError("报告 ID 已存在，拒绝覆盖已有报告")

    def complete_job_with_report(
        self,
        job: ReviewJob,
        report: ReviewReport,
        worker_id: str,
    ) -> bool:
        """Atomically persist a report and complete a currently owned job."""
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE review_jobs
                    SET status = %s,
                        filename = %s,
                        payload_path = %s,
                        use_span_extraction = %s,
                        review_perspective = %s,
                        report_id = %s,
                        error = %s,
                        attempts = %s,
                        max_attempts = %s,
                        next_run_at = %s,
                        last_error_code = %s,
                        last_error_at = %s,
                        dead_lettered_at = %s,
                        lease_owner = %s,
                        lease_expires_at = %s,
                        heartbeat_at = %s,
                        updated_at = %s
                    WHERE job_id = %s
                      AND status = %s
                      AND lease_owner = %s
                      AND lease_expires_at > now()
                    RETURNING job_id
                    """,
                    (
                        job.status.value,
                        job.filename,
                        job.payload_path,
                        job.use_span_extraction,
                        job.review_perspective.value,
                        job.report_id,
                        job.error,
                        job.attempts,
                        job.max_attempts,
                        job.next_run_at,
                        job.last_error_code,
                        job.last_error_at,
                        job.dead_lettered_at,
                        job.lease_owner,
                        job.lease_expires_at,
                        job.heartbeat_at,
                        job.updated_at,
                        job.job_id,
                        "running",
                        worker_id,
                    ),
                )
                if cur.fetchone() is None:
                    return False
                self._save_report_with_cursor(cur, report)
                return True

    def complete_job_with_report_and_audit(
        self,
        job: ReviewJob,
        report: ReviewReport,
        worker_id: str,
        audits: list[dict[str, Any]],
    ) -> bool:
        """Complete a leased job, create its report, and append audits atomically."""
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE review_jobs
                    SET status = %s, filename = %s, payload_path = %s,
                        use_span_extraction = %s, review_perspective = %s,
                        report_id = %s, error = %s, attempts = %s,
                        max_attempts = %s, next_run_at = %s,
                        last_error_code = %s, last_error_at = %s,
                        dead_lettered_at = %s, lease_owner = %s,
                        lease_expires_at = %s, heartbeat_at = %s, updated_at = %s
                    WHERE job_id = %s AND status = %s AND lease_owner = %s
                      AND lease_expires_at > now()
                    RETURNING job_id
                    """,
                    (
                        job.status.value, job.filename, job.payload_path,
                        job.use_span_extraction, job.review_perspective.value,
                        job.report_id, job.error, job.attempts, job.max_attempts,
                        job.next_run_at, job.last_error_code, job.last_error_at,
                        job.dead_lettered_at, job.lease_owner, job.lease_expires_at,
                        job.heartbeat_at, job.updated_at, job.job_id, "running", worker_id,
                    ),
                )
                if cur.fetchone() is None:
                    return False
                self._save_report_with_cursor(cur, report)
                for audit in audits:
                    self._append_audit_record_with_cursor(cur, audit)
                return True

    def save_report_if_revision(self, report: ReviewReport, expected_revision: int) -> bool:
        with self._connect() as conn:
            with conn.cursor() as cur:
                return self._update_report_if_revision_with_cursor(
                    cur,
                    report,
                    expected_revision,
                )

    def _update_report_if_revision_with_cursor(
        self,
        cur: Any,
        report: ReviewReport,
        expected_revision: int,
    ) -> bool:
        payload = _json(report.model_dump(mode="json"))
        summary = _json(report.summary.model_dump(mode="json"))
        now = datetime.now(timezone.utc)
        cur.execute(
            """
            UPDATE reports
            SET contract_name = %s,
                contract_type = %s,
                created_at = %s,
                summary = %s::jsonb,
                payload = %s::jsonb,
                updated_at = %s
            WHERE report_id = %s
              AND COALESCE((payload ->> %s)::integer, 1) = %s
            """,
            (
                report.contract_name,
                report.contract_type,
                report.created_at,
                summary,
                payload,
                now,
                report.report_id,
                "revision",
                expected_revision,
            ),
        )
        return bool(cur.rowcount)

    def save_report_if_revision_with_audit(
        self,
        report: ReviewReport,
        expected_revision: int,
        *,
        audit_action: str,
        audit_resource_type: str,
        audit_resource_id: str,
        audit_detail: dict[str, Any],
        actor_id: str | None,
        credential_id: str | None,
    ) -> bool:
        """Atomically update a reviewed report and append its audit event."""
        with self._connect() as conn:
            with conn.cursor() as cur:
                if not self._update_report_if_revision_with_cursor(
                    cur,
                    report,
                    expected_revision,
                ):
                    return False
                self._append_audit_with_cursor(
                    cur,
                    audit_action,
                    audit_resource_type,
                    audit_resource_id,
                    audit_detail,
                    actor_id=actor_id,
                    credential_id=credential_id,
                )
                return True

    def get_report(self, report_id: str) -> ReviewReport | None:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT payload FROM reports WHERE report_id = %s", (report_id,))
                row = cur.fetchone()
        if not row:
            return None
        return ReviewReport.model_validate(_maybe_json(row[0]))

    def list_reports(self) -> list[ReviewReport]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT payload FROM reports ORDER BY created_at DESC")
                rows = cur.fetchall()
        return [ReviewReport.model_validate(_maybe_json(row[0])) for row in rows]

    def list_report_summaries(
        self,
        limit: int = 100,
        cursor: str | None = None,
    ) -> dict[str, Any]:
        """归档列表专用投影:只读 summary 列,不反序列化整份报告 payload。

        列表页只需要 9 个汇总字段;全量 payload(合同全文+条款+trace)的读放大
        随报告数量线性恶化,summary 列本来就是为此写入的。
        """
        page_limit = max(1, min(int(limit), 200))
        position = decode_cursor(cursor)
        query = "SELECT report_id, contract_name, contract_type, created_at, summary FROM reports"
        params: list[Any] = []
        if position is not None:
            query += " WHERE (created_at, report_id) < (%s::timestamptz, %s)"
            params.extend(position)
        query += " ORDER BY created_at DESC, report_id DESC LIMIT %s"
        params.append(page_limit + 1)
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(query, tuple(params))
                rows = cur.fetchall()
        has_more = len(rows) > page_limit
        visible = rows[:page_limit]
        items = [
            {
                "report_id": row[0],
                "contract_name": row[1],
                "contract_type": row[2],
                "created_at": row[3],
                "summary": dict(_maybe_json(row[4]) or {}),
            }
            for row in visible
        ]
        next_cursor = None
        if has_more and visible:
            created_at = visible[-1][3]
            created_text = created_at.isoformat() if hasattr(created_at, "isoformat") else str(created_at)
            next_cursor = encode_cursor(created_text, str(visible[-1][0]))
        return {"items": items, "next_cursor": next_cursor, "has_more": has_more}

    def delete_report(self, report_id: str) -> bool:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM reports WHERE report_id = %s", (report_id,))
                return bool(cur.rowcount)

    def delete_jobs_for_report(self, report_id: str) -> int:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM review_jobs WHERE report_id = %s", (report_id,))
                return int(cur.rowcount)

    def delete_report_with_jobs(
        self,
        report_id: str,
        *,
        audit_detail: dict[str, Any] | None = None,
        actor_id: str | None = None,
        credential_id: str | None = None,
    ) -> bool:
        """单事务删除报告与其关联任务,并原子追加审计。

        旧路径是两个独立事务,中间崩溃会留下指向已删报告的孤儿任务;
        且 report.delete 的审计走 best-effort,可静默丢失。这里三者同事务:
        审计写入失败时删除一并回滚(与规则治理的 *_with_audit 语义一致)。
        """
        deleted, _payload_paths = self.delete_report_with_jobs_and_payloads(
            report_id,
            audit_detail=audit_detail,
            actor_id=actor_id,
            credential_id=credential_id,
        )
        return deleted

    def delete_report_with_jobs_and_payloads(
        self,
        report_id: str,
        *,
        audit_detail: dict[str, Any] | None = None,
        actor_id: str | None = None,
        credential_id: str | None = None,
    ) -> tuple[bool, list[str]]:
        """Atomically delete database records and return payloads for post-commit cleanup."""
        with self._connect() as conn:
            with conn.cursor() as cur:
                self._payload_cleanup_repository.enqueue_report_payloads_with_cursor(
                    cur, report_id
                )
                cur.execute(
                    "DELETE FROM review_jobs WHERE report_id = %s RETURNING payload_path",
                    (report_id,),
                )
                payload_paths = [str(row[0]) for row in cur.fetchall() if row[0]]
                cur.execute("DELETE FROM reports WHERE report_id = %s", (report_id,))
                if not cur.rowcount:
                    return False, []
                self._append_audit_with_cursor(
                    cur,
                    "report.delete",
                    "report",
                    report_id,
                    audit_detail or {},
                    actor_id=actor_id,
                    credential_id=credential_id,
                )
                return True, payload_paths

    def save_job(self, job: ReviewJob) -> None:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO review_jobs (
                        job_id, status, filename, payload_path, use_span_extraction,
                        review_perspective, report_id, error, attempts, max_attempts,
                        next_run_at, last_error_code, last_error_at, dead_lettered_at, lease_owner,
                        lease_expires_at, heartbeat_at, created_at, updated_at
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                            %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    ON CONFLICT (job_id) DO UPDATE SET
                        status = EXCLUDED.status,
                        filename = EXCLUDED.filename,
                        payload_path = EXCLUDED.payload_path,
                        use_span_extraction = EXCLUDED.use_span_extraction,
                        review_perspective = EXCLUDED.review_perspective,
                        report_id = EXCLUDED.report_id,
                        error = EXCLUDED.error,
                        attempts = EXCLUDED.attempts,
                        max_attempts = EXCLUDED.max_attempts,
                        next_run_at = EXCLUDED.next_run_at,
                        last_error_code = EXCLUDED.last_error_code,
                        last_error_at = EXCLUDED.last_error_at,
                        dead_lettered_at = EXCLUDED.dead_lettered_at,
                        lease_owner = EXCLUDED.lease_owner,
                        lease_expires_at = EXCLUDED.lease_expires_at,
                        heartbeat_at = EXCLUDED.heartbeat_at,
                        updated_at = EXCLUDED.updated_at
                    """,
                    (
                        job.job_id,
                        job.status.value,
                        job.filename,
                        job.payload_path,
                        job.use_span_extraction,
                        job.review_perspective.value,
                        job.report_id,
                        job.error,
                        job.attempts,
                        job.max_attempts,
                        job.next_run_at,
                        job.last_error_code,
                        job.last_error_at,
                        job.dead_lettered_at,
                        job.lease_owner,
                        job.lease_expires_at,
                        job.heartbeat_at,
                        job.created_at,
                        job.updated_at,
                    ),
                )

    def get_job(self, job_id: str) -> ReviewJob | None:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT job_id, status, filename, payload_path, use_span_extraction,
                           review_perspective, report_id, error, attempts, max_attempts,
                           next_run_at, last_error_code, last_error_at, dead_lettered_at, lease_owner,
                           lease_expires_at, heartbeat_at, created_at, updated_at
                    FROM review_jobs WHERE job_id = %s
                    """,
                    (job_id,),
                )
                row = cur.fetchone()
        if not row:
            return None
        return _job_from_row(row)

    def delete_dead_letter_job(self, job_id: str) -> bool:
        with self._connect() as conn:
            with conn.cursor() as cur:
                self._payload_cleanup_repository.enqueue_dead_letter_with_cursor(
                    cur, job_id
                )
                cur.execute(
                    "DELETE FROM review_jobs WHERE job_id = %s AND status = 'dead_letter'",
                    (job_id,),
                )
                return bool(cur.rowcount)

    def delete_dead_letter_job_with_audit(
        self,
        job_id: str,
        audit: dict[str, Any],
    ) -> bool:
        with self._connect() as conn:
            with conn.cursor() as cur:
                self._payload_cleanup_repository.enqueue_dead_letter_with_cursor(
                    cur, job_id
                )
                cur.execute(
                    "DELETE FROM review_jobs WHERE job_id = %s AND status = 'dead_letter'",
                    (job_id,),
                )
                if not cur.rowcount:
                    return False
                self._append_audit_record_with_cursor(cur, audit)
                return True

    def purge_expired_dead_letter_jobs(
        self,
        before: datetime,
    ) -> list[tuple[str, str | None]]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                self._payload_cleanup_repository.enqueue_expired_dead_letters_with_cursor(
                    cur, before
                )
                cur.execute(
                    """
                    DELETE FROM review_jobs
                    WHERE status = 'dead_letter'
                      AND COALESCE(dead_lettered_at, updated_at) < %s
                    RETURNING job_id, payload_path
                    """,
                    (before,),
                )
                return [(str(row[0]), row[1]) for row in cur.fetchall()]

    def purge_expired_dead_letter_jobs_with_audit(
        self,
        before: datetime,
        audit_template: dict[str, Any],
    ) -> list[tuple[str, str | None]]:
        """Delete expired dead letters and append each audit in one transaction."""
        with self._connect() as conn:
            with conn.cursor() as cur:
                self._payload_cleanup_repository.enqueue_expired_dead_letters_with_cursor(
                    cur, before
                )
                cur.execute(
                    """
                    DELETE FROM review_jobs
                    WHERE status = 'dead_letter'
                      AND COALESCE(dead_lettered_at, updated_at) < %s
                    RETURNING job_id, payload_path
                    """,
                    (before,),
                )
                rows = [(str(row[0]), row[1]) for row in cur.fetchall()]
                for job_id, _payload_path in rows:
                    audit = dict(audit_template)
                    audit["resource_id"] = job_id
                    self._append_audit_record_with_cursor(cur, audit)
                return rows

    def list_jobs(self, status: str | None = None) -> list[ReviewJob]:
        sql = """
            SELECT job_id, status, filename, payload_path, use_span_extraction,
                   review_perspective, report_id, error, attempts, max_attempts,
                   next_run_at, last_error_code, last_error_at, dead_lettered_at, lease_owner,
                   lease_expires_at, heartbeat_at, created_at, updated_at
            FROM review_jobs
        """
        params: tuple = ()
        if status is not None:
            sql += " WHERE status = %s"
            params = (status,)
        sql += " ORDER BY created_at ASC"
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, params)
                rows = cur.fetchall()
        return [_job_from_row(row) for row in rows]

    def count_jobs_by_status(self) -> dict[str, int]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT status, COUNT(*) FROM review_jobs GROUP BY status")
                rows = cur.fetchall()
        return {str(status): int(count) for status, count in rows}

    def list_terminal_job_payloads(self, limit: int = 100) -> list[tuple[str, str]]:
        """Return terminal job payload paths visible to the current tenant."""
        return self._payload_cleanup_repository.list_terminal_job_payloads(limit)

    def mark_terminal_job_payload_cleaned(self, job_id: str, payload_path: str) -> bool:
        """Clear a terminal job's payload reference after unlink or confirmed absence."""
        return self._payload_cleanup_repository.mark_terminal_job_payload_cleaned(
            job_id, payload_path
        )

    def list_job_payload_cleanups(self, limit: int = 100) -> list[tuple[str, str]]:
        """Return durable payload cleanup work that is due for this tenant."""
        return self._payload_cleanup_repository.list_cleanups(limit)

    def complete_job_payload_cleanup(self, cleanup_id: str) -> bool:
        return self._payload_cleanup_repository.complete_cleanup(cleanup_id)

    def complete_job_payload_cleanup_by_path(self, payload_path: str) -> int:
        return self._payload_cleanup_repository.complete_cleanup_by_path(payload_path)

    def fail_job_payload_cleanup(self, cleanup_id: str, error: str) -> bool:
        """Record a bounded diagnostic and exponentially defer the next retry."""
        return self._payload_cleanup_repository.fail_cleanup(cleanup_id, error)

    def claim_job(self, job_id: str, worker_id: str, lease_seconds: int = 300) -> ReviewJob | None:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE review_jobs
                    SET status = %s,
                        attempts = attempts + 1,
                        next_run_at = NULL,
                        lease_owner = %s,
                        lease_expires_at = now() + make_interval(secs => %s),
                        heartbeat_at = now(),
                        updated_at = now()
                    WHERE job_id = %s
                      AND attempts < max_attempts
                      AND (
                          (status = %s AND (next_run_at IS NULL OR next_run_at <= now()))
                          OR (status = %s AND (lease_expires_at IS NULL OR lease_expires_at <= now()))
                      )
                    RETURNING job_id, status, filename, payload_path, use_span_extraction,
                              review_perspective, report_id, error, attempts, max_attempts,
                              next_run_at, last_error_code, last_error_at, dead_lettered_at, lease_owner,
                              lease_expires_at, heartbeat_at, created_at, updated_at
                    """,
                    ("running", worker_id, max(1, lease_seconds), job_id, "queued", "running"),
                )
                row = cur.fetchone()
        return _job_from_row(row) if row else None

    def claim_jobs(self, limit: int, worker_id: str, lease_seconds: int = 300) -> list[ReviewJob]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    WITH candidates AS (
                        SELECT job_id
                        FROM review_jobs
                        WHERE attempts < max_attempts
                          AND (
                              (status = %s AND (next_run_at IS NULL OR next_run_at <= now()))
                              OR (status = %s AND (lease_expires_at IS NULL OR lease_expires_at <= now()))
                          )
                        ORDER BY COALESCE(next_run_at, created_at) ASC, created_at ASC
                        FOR UPDATE SKIP LOCKED
                        LIMIT %s
                    )
                    UPDATE review_jobs AS jobs
                    SET status = %s,
                        attempts = jobs.attempts + 1,
                        next_run_at = NULL,
                        lease_owner = %s,
                        lease_expires_at = now() + make_interval(secs => %s),
                        heartbeat_at = now(),
                        updated_at = now()
                    FROM candidates
                    WHERE jobs.job_id = candidates.job_id
                    RETURNING jobs.job_id, jobs.status, jobs.filename, jobs.payload_path,
                              jobs.use_span_extraction, jobs.review_perspective, jobs.report_id,
                              jobs.error, jobs.attempts, jobs.max_attempts, jobs.next_run_at,
                              jobs.last_error_code, jobs.last_error_at, jobs.dead_lettered_at,
                              jobs.lease_owner, jobs.lease_expires_at,
                              jobs.heartbeat_at, jobs.created_at, jobs.updated_at
                    """,
                    ("queued", "running", max(0, limit), "running", worker_id, max(1, lease_seconds)),
                )
                rows = cur.fetchall()
        return sorted((_job_from_row(row) for row in rows), key=lambda item: item.created_at)

    def sweep_exhausted_jobs(self) -> int:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE review_jobs
                    SET status = 'dead_letter',
                        error = %s,
                        last_error_code = COALESCE(last_error_code, 'retry_exhausted'),
                        last_error_at = now(),
                        dead_lettered_at = now(),
                        lease_owner = NULL,
                        lease_expires_at = NULL,
                        updated_at = now()
                    WHERE status = 'running'
                      AND attempts >= max_attempts
                      AND (lease_expires_at IS NULL OR lease_expires_at <= now())
                    RETURNING job_id, attempts
                    """,
                    ("审查任务多次重试后仍失败",),
                )
                rows = cur.fetchall()
                for job_id, attempts in rows:
                    self._append_audit_with_cursor(
                        cur,
                        "job.dead_letter",
                        "review_job",
                        str(job_id),
                        {"reason": "retry_exhausted", "attempts": int(attempts)},
                        actor_id="system:worker",
                        credential_id="internal",
                    )
                return len(rows)

    def create_job_with_audit(
        self,
        job: ReviewJob,
        audit: dict[str, Any],
    ) -> None:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO review_jobs (
                        job_id, status, filename, payload_path, use_span_extraction,
                        review_perspective, report_id, error, attempts, max_attempts,
                        next_run_at, last_error_code, last_error_at, dead_lettered_at,
                        lease_owner, lease_expires_at, heartbeat_at, created_at, updated_at
                    ) VALUES (
                        %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                        %s, %s, %s, %s, %s, %s, %s, %s, %s
                    )
                    """,
                    (
                        job.job_id,
                        job.status.value,
                        job.filename,
                        job.payload_path,
                        job.use_span_extraction,
                        job.review_perspective.value,
                        job.report_id,
                        job.error,
                        job.attempts,
                        job.max_attempts,
                        job.next_run_at,
                        job.last_error_code,
                        job.last_error_at,
                        job.dead_lettered_at,
                        job.lease_owner,
                        job.lease_expires_at,
                        job.heartbeat_at,
                        job.created_at,
                        job.updated_at,
                    ),
                )
                self._append_audit_record_with_cursor(cur, audit)

    def create_job_idempotently(
        self,
        job: ReviewJob,
        key_hash: str,
        fingerprint: str,
        scope: str = "global",
    ) -> tuple[ReviewJob, bool]:
        return self._create_job_idempotently(
            job,
            key_hash,
            fingerprint,
            scope=scope,
            audit=None,
        )

    def create_job_idempotently_with_audit(
        self,
        job: ReviewJob,
        key_hash: str,
        fingerprint: str,
        audit: dict[str, Any],
        scope: str = "global",
    ) -> tuple[ReviewJob, bool]:
        return self._create_job_idempotently(
            job,
            key_hash,
            fingerprint,
            scope=scope,
            audit=audit,
        )

    def _create_job_idempotently(
        self,
        job: ReviewJob,
        key_hash: str,
        fingerprint: str,
        *,
        scope: str,
        audit: dict[str, Any] | None,
    ) -> tuple[ReviewJob, bool]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO review_jobs (
                        job_id, status, filename, payload_path, use_span_extraction,
                        review_perspective, report_id, error, attempts, max_attempts,
                        next_run_at, last_error_code, last_error_at, dead_lettered_at,
                        lease_owner, lease_expires_at, heartbeat_at, created_at, updated_at,
                        idempotency_scope, idempotency_key_hash, request_fingerprint
                    ) VALUES (
                        %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                        %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s
                    )
                    ON CONFLICT DO NOTHING
                    RETURNING job_id
                    """,
                    (
                        job.job_id,
                        job.status.value,
                        job.filename,
                        job.payload_path,
                        job.use_span_extraction,
                        job.review_perspective.value,
                        job.report_id,
                        job.error,
                        job.attempts,
                        job.max_attempts,
                        job.next_run_at,
                        job.last_error_code,
                        job.last_error_at,
                        job.dead_lettered_at,
                        job.lease_owner,
                        job.lease_expires_at,
                        job.heartbeat_at,
                        job.created_at,
                        job.updated_at,
                        scope,
                        key_hash,
                        fingerprint,
                    ),
                )
                if cur.fetchone() is not None:
                    if audit is not None:
                        self._append_audit_record_with_cursor(cur, audit)
                    return job, True
                cur.execute(
                    """
                    SELECT request_fingerprint,
                           job_id, status, filename, payload_path, use_span_extraction,
                           review_perspective, report_id, error, attempts, max_attempts,
                           next_run_at, last_error_code, last_error_at, dead_lettered_at,
                           lease_owner, lease_expires_at, heartbeat_at, created_at, updated_at
                    FROM review_jobs
                    WHERE idempotency_scope = %s AND idempotency_key_hash = %s
                    """,
                    (scope, key_hash),
                )
                row = cur.fetchone()
                if row is None:
                    raise RuntimeError("idempotent job insert conflicted without an existing row")
                if row[0] != fingerprint:
                    raise ValueError("idempotency key conflicts with another request")
                return _job_from_row(row[1:]), False

    def requeue_job(self, job_id: str, additional_attempts: int = 3) -> ReviewJob | None:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE review_jobs
                    SET status = 'queued',
                        max_attempts = attempts + %s,
                        next_run_at = now(),
                        error = NULL,
                        dead_lettered_at = NULL,
                        lease_owner = NULL,
                        lease_expires_at = NULL,
                        updated_at = now()
                    WHERE job_id = %s AND status = 'dead_letter'
                    RETURNING job_id, status, filename, payload_path, use_span_extraction,
                              review_perspective, report_id, error, attempts, max_attempts,
                              next_run_at, last_error_code, last_error_at, dead_lettered_at,
                              lease_owner, lease_expires_at, heartbeat_at, created_at, updated_at
                    """,
                    (max(1, additional_attempts), job_id),
                )
                row = cur.fetchone()
        return _job_from_row(row) if row else None

    def requeue_job_with_audit(
        self,
        job_id: str,
        additional_attempts: int,
        audit: dict[str, Any],
    ) -> ReviewJob | None:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE review_jobs
                    SET status = 'queued',
                        max_attempts = attempts + %s,
                        next_run_at = now(),
                        error = NULL,
                        dead_lettered_at = NULL,
                        lease_owner = NULL,
                        lease_expires_at = NULL,
                        updated_at = now()
                    WHERE job_id = %s AND status = 'dead_letter'
                    RETURNING job_id, status, filename, payload_path, use_span_extraction,
                              review_perspective, report_id, error, attempts, max_attempts,
                              next_run_at, last_error_code, last_error_at, dead_lettered_at,
                              lease_owner, lease_expires_at, heartbeat_at, created_at, updated_at
                    """,
                    (max(1, additional_attempts), job_id),
                )
                row = cur.fetchone()
                if row is None:
                    return None
                self._append_audit_record_with_cursor(cur, audit)
                return _job_from_row(row)

    def heartbeat_job(self, job_id: str, worker_id: str, lease_seconds: int = 300) -> bool:
        """Renew a running job lease only while ``worker_id`` still owns it."""
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE review_jobs
                    SET lease_expires_at = now() + make_interval(secs => %s),
                        heartbeat_at = now(),
                        updated_at = now()
                    WHERE job_id = %s
                      AND status = %s
                      AND lease_owner = %s
                      AND lease_expires_at > now()
                    """,
                    (max(1, lease_seconds), job_id, "running", worker_id),
                )
                return bool(cur.rowcount)

    def update_job_if_owner(self, job: ReviewJob, worker_id: str) -> bool:
        """Persist a worker result only if the current running lease is still owned."""
        with self._connect() as conn:
            with conn.cursor() as cur:
                return self._update_job_if_owner_with_cursor(cur, job, worker_id)

    def update_job_if_owner_with_audit(
        self,
        job: ReviewJob,
        worker_id: str,
        audit: dict[str, Any],
    ) -> bool:
        """Persist a leased worker transition and its audit in one transaction."""
        with self._connect() as conn:
            with conn.cursor() as cur:
                if not self._update_job_if_owner_with_cursor(cur, job, worker_id):
                    return False
                self._append_audit_record_with_cursor(cur, audit)
                return True

    @staticmethod
    def _update_job_if_owner_with_cursor(cur: Any, job: ReviewJob, worker_id: str) -> bool:
        cur.execute(
            """
            UPDATE review_jobs
            SET status = %s,
                filename = %s,
                payload_path = %s,
                use_span_extraction = %s,
                review_perspective = %s,
                report_id = %s,
                error = %s,
                attempts = %s,
                max_attempts = %s,
                next_run_at = %s,
                last_error_code = %s,
                last_error_at = %s,
                dead_lettered_at = %s,
                lease_owner = %s,
                lease_expires_at = %s,
                heartbeat_at = %s,
                updated_at = %s
            WHERE job_id = %s
              AND status = %s
              AND lease_owner = %s
              AND lease_expires_at > now()
            """,
            (
                job.status.value,
                job.filename,
                job.payload_path,
                job.use_span_extraction,
                job.review_perspective.value,
                job.report_id,
                job.error,
                job.attempts,
                job.max_attempts,
                job.next_run_at,
                job.last_error_code,
                job.last_error_at,
                job.dead_lettered_at,
                job.lease_owner,
                job.lease_expires_at,
                job.heartbeat_at,
                job.updated_at,
                job.job_id,
                "running",
                worker_id,
            ),
        )
        return bool(cur.rowcount)

    # -- evaluation samples, candidates, and runs -- #
    def create_real_sample(self, sample: dict[str, Any]) -> dict[str, Any]:
        return self._evaluation_repository.create_real_sample(sample)

    def create_real_sample_with_audit(
        self,
        sample: dict[str, Any],
        audit: dict[str, Any],
    ) -> dict[str, Any]:
        return self._evaluation_repository.create_real_sample_with_audit(sample, audit)

    def list_real_samples(
        self,
        *,
        limit: int | None = None,
        offset: int = 0,
        include_holdout: bool = True,
    ) -> list[dict[str, Any]]:
        return self._evaluation_repository.list_real_samples(
            limit=limit,
            offset=offset,
            include_holdout=include_holdout,
        )

    def list_real_samples_page(
        self,
        *,
        limit: int,
        cursor: str | None = None,
        include_holdout: bool = True,
    ) -> dict[str, Any]:
        return self._evaluation_repository.list_real_samples_page(
            limit=limit,
            cursor=cursor,
            include_holdout=include_holdout,
        )

    def update_real_sample(
        self,
        sample_id: str,
        updates: dict[str, Any],
    ) -> dict[str, Any] | None:
        return self._evaluation_repository.update_real_sample(sample_id, updates)

    def update_real_sample_if_label_fingerprint(
        self,
        sample_id: str,
        expected_label_fingerprint: str,
        updates: dict[str, Any],
    ) -> dict[str, Any] | None:
        """Atomically apply verification fields if the governed label is unchanged."""
        return self._evaluation_repository.update_real_sample_if_label_fingerprint(
            sample_id,
            expected_label_fingerprint,
            updates,
        )

    def update_real_sample_with_audit(
        self,
        sample_id: str,
        updates: dict[str, Any],
        audit: dict[str, Any],
        *,
        expected_label_fingerprint: str | None = None,
        expected_review_perspective: str | None = None,
        expected_split: str | None = None,
        expected_label_status: str | None = None,
    ) -> dict[str, Any] | None:
        return self._evaluation_repository.update_real_sample_with_audit(
            sample_id,
            updates,
            audit,
            expected_label_fingerprint=expected_label_fingerprint,
            expected_review_perspective=expected_review_perspective,
            expected_split=expected_split,
            expected_label_status=expected_label_status,
        )

    def delete_real_sample(self, sample_id: str) -> bool:
        return self._evaluation_repository.delete_real_sample(sample_id)

    def delete_real_sample_with_audit(
        self,
        sample_id: str,
        audit: dict[str, Any],
        *,
        expected_label_fingerprint: str | None = None,
        expected_review_perspective: str | None = None,
        expected_split: str | None = None,
        expected_label_status: str | None = None,
    ) -> bool:
        return self._evaluation_repository.delete_real_sample_with_audit(
            sample_id,
            audit,
            expected_label_fingerprint=expected_label_fingerprint,
            expected_review_perspective=expected_review_perspective,
            expected_split=expected_split,
            expected_label_status=expected_label_status,
        )

    def create_rule_candidate(self, candidate: dict[str, Any]) -> dict[str, Any]:
        return self._evaluation_repository.create_rule_candidate(candidate)

    def create_rule_candidate_with_audit(
        self,
        candidate: dict[str, Any],
        audit: dict[str, Any],
    ) -> dict[str, Any]:
        return self._evaluation_repository.create_rule_candidate_with_audit(
            candidate, audit
        )

    def list_rule_candidates(
        self,
        status: str = "all",
        *,
        limit: int | None = None,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        return self._evaluation_repository.list_rule_candidates(
            status,
            limit=limit,
            offset=offset,
        )

    def list_rule_candidates_page(
        self,
        status: str = "all",
        *,
        limit: int,
        cursor: str | None = None,
    ) -> dict[str, Any]:
        return self._evaluation_repository.list_rule_candidates_page(
            status,
            limit=limit,
            cursor=cursor,
        )

    def transition_rule_candidate(
        self,
        candidate_id: str,
        expected_status: str,
        new_status: str,
    ) -> dict[str, Any] | None:
        return self._evaluation_repository.transition_rule_candidate(
            candidate_id, expected_status, new_status
        )

    def transition_rule_candidate_with_audit(
        self,
        candidate_id: str,
        expected_status: str,
        new_status: str,
        audit: dict[str, Any],
    ) -> dict[str, Any] | None:
        return self._evaluation_repository.transition_rule_candidate_with_audit(
            candidate_id, expected_status, new_status, audit
        )

    def delete_rule_candidate(self, candidate_id: str) -> bool:
        return self._evaluation_repository.delete_rule_candidate(candidate_id)

    def record_evaluation_run(self, run: dict[str, Any]) -> None:
        self._evaluation_repository.record_evaluation_run(run)

    def record_evaluation_run_with_audit(
        self,
        run: dict[str, Any],
        audit: dict[str, Any],
    ) -> None:
        self._evaluation_repository.record_evaluation_run_with_audit(run, audit)

    def list_evaluation_runs(self, limit: int = 12) -> list[dict[str, Any]]:
        return self._evaluation_repository.list_evaluation_runs(limit)

    def reset_evaluation_runs(self) -> None:
        self._evaluation_repository.reset_evaluation_runs()

    def reset_evaluation_runs_with_audit(self, audit: dict[str, Any]) -> None:
        self._evaluation_repository.reset_evaluation_runs_with_audit(audit)

    # -- runtime rule state and immutable versions -- #
    def get_rule_runtime_revision(self, scope: str = "default") -> int | None:
        """轻量读取当前规则 revision,供热路径在版本未变时短路全量同步。"""
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT revision FROM rule_runtime_state WHERE scope = %s",
                    (scope,),
                )
                row = cur.fetchone()
        return int(row[0]) if row else None

    def get_rule_runtime_state(self, scope: str = "default") -> dict[str, Any] | None:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT revision, payload, active_version_id FROM rule_runtime_state WHERE scope = %s",
                    (scope,),
                )
                row = cur.fetchone()
        if row is None:
            return None
        payload = dict(_maybe_json(row[1]))
        payload["revision"] = int(row[0])
        payload["active_version_id"] = row[2]
        return payload

    def save_rule_runtime_state(
        self,
        snapshot: dict[str, Any],
        *,
        expected_revision: int,
        active_version_id: str | None = None,
        scope: str = "default",
    ) -> dict[str, Any] | None:
        payload = dict(snapshot)
        with self._connect() as conn:
            with conn.cursor() as cur:
                if expected_revision == 0:
                    cur.execute(
                        """
                        INSERT INTO rule_runtime_state (
                            scope, revision, payload, active_version_id, updated_at
                        ) VALUES (%s, 1, %s::jsonb, %s, now())
                        ON CONFLICT (tenant_id, scope) DO NOTHING
                        RETURNING revision
                        """,
                        (scope, _json(payload), active_version_id),
                    )
                else:
                    cur.execute(
                        """
                        UPDATE rule_runtime_state
                        SET revision = revision + 1,
                            payload = %s::jsonb,
                            active_version_id = %s,
                            updated_at = now()
                        WHERE scope = %s AND revision = %s
                        RETURNING revision
                        """,
                        (_json(payload), active_version_id, scope, expected_revision),
                    )
                row = cur.fetchone()
        if row is None:
            return None
        payload["revision"] = int(row[0])
        payload["active_version_id"] = active_version_id
        return payload

    def save_rule_runtime_state_with_audit(
        self,
        snapshot: dict[str, Any],
        *,
        expected_revision: int,
        audit_action: str,
        audit_resource_type: str,
        audit_resource_id: str,
        audit_detail: dict[str, Any] | None = None,
        actor_id: str | None = None,
        credential_id: str | None = None,
        request_id: str | None = None,
        request_method: str | None = None,
        request_path: str | None = None,
        active_version_id: str | None = None,
        scope: str = "default",
    ) -> dict[str, Any] | None:
        """CAS-update shared rules and append compliance audit in one transaction."""
        payload = dict(snapshot)
        try:
            with self._connect() as conn:
                with conn.cursor() as cur:
                    if expected_revision == 0:
                        cur.execute(
                            """
                            INSERT INTO rule_runtime_state (
                                scope, revision, payload, active_version_id, updated_at
                            ) VALUES (%s, 1, %s::jsonb, %s, now())
                            ON CONFLICT (tenant_id, scope) DO NOTHING
                            RETURNING revision
                            """,
                            (scope, _json(payload), active_version_id),
                        )
                    else:
                        cur.execute(
                            """
                            UPDATE rule_runtime_state
                            SET revision = revision + 1,
                                payload = %s::jsonb,
                                active_version_id = %s,
                                updated_at = now()
                            WHERE scope = %s AND revision = %s
                            RETURNING revision
                            """,
                            (_json(payload), active_version_id, scope, expected_revision),
                        )
                    row = cur.fetchone()
                    if row is None:
                        raise _RuleStateConflict()
                    self._append_audit_with_cursor(
                        cur,
                        audit_action,
                        audit_resource_type,
                        audit_resource_id,
                        audit_detail or {},
                        actor_id=actor_id,
                        credential_id=credential_id,
                        request_id=request_id,
                        request_method=request_method,
                        request_path=request_path,
                    )
                    revision = int(row[0])
        except _RuleStateConflict:
            return None
        payload["revision"] = revision
        payload["active_version_id"] = active_version_id
        return payload

    def save_rule_version_record(
        self,
        version_id: str,
        payload: dict[str, Any],
        *,
        parent_version_id: str | None = None,
    ) -> None:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO rule_versions (
                        version_id, payload, created_at, parent_version_id
                    ) VALUES (%s, %s::jsonb, %s, %s)
                    ON CONFLICT (version_id) DO NOTHING
                    """,
                    (
                        version_id,
                        _json(payload),
                        payload["created_at"],
                        parent_version_id,
                    ),
                )

    def get_rule_version_record(self, version_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT payload FROM rule_versions WHERE version_id = %s",
                    (version_id,),
                )
                row = cur.fetchone()
        return _maybe_json(row[0]) if row else None

    @staticmethod
    def _insert_rule_version_idempotently(
        cur: Any,
        version: dict[str, Any],
    ) -> None:
        """Insert once; an existing ID is valid only for identical payload content."""
        version_id = str(version["version_id"])
        cur.execute(
            """
            INSERT INTO rule_versions (
                version_id, payload, created_at, parent_version_id
            ) VALUES (%s, %s::jsonb, %s, %s)
            ON CONFLICT (version_id) DO NOTHING
            RETURNING version_id
            """,
            (
                version_id,
                _json(version),
                version["created_at"],
                version.get("parent_version_id"),
            ),
        )
        if cur.fetchone() is not None:
            return
        cur.execute(
            "SELECT payload FROM rule_versions WHERE version_id = %s",
            (version_id,),
        )
        existing = cur.fetchone()
        if existing is None or _canonical_json(_maybe_json(existing[0])) != _canonical_json(version):
            raise _RuleStateConflict()

    def list_rule_version_records(
        self,
        *,
        limit: int | None = None,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        active = self.get_rule_runtime_state()
        active_version_id = active.get("active_version_id") if active else None
        with self._connect() as conn:
            with conn.cursor() as cur:
                sql = "SELECT payload FROM rule_versions ORDER BY created_at DESC"
                params: tuple[Any, ...] = ()
                if limit is not None:
                    sql += " LIMIT %s OFFSET %s"
                    params = (max(1, min(int(limit), 200)), max(0, int(offset)))
                cur.execute(sql, params)
                rows = cur.fetchall()
        versions = []
        for row in rows:
            payload = dict(_maybe_json(row[0]))
            payload["is_active"] = payload.get("version_id") == active_version_id
            versions.append(payload)
        return versions

    def list_rule_version_records_page(
        self,
        *,
        limit: int,
        cursor: str | None = None,
    ) -> dict[str, Any]:
        page_limit = max(1, min(int(limit), 200))
        position = decode_cursor(cursor)
        active = self.get_rule_runtime_state()
        active_version_id = active.get("active_version_id") if active else None
        sql = "SELECT payload, created_at, version_id FROM rule_versions"
        params: list[Any] = []
        if position is not None:
            sql += " WHERE (created_at, version_id) < (%s::timestamptz, %s)"
            params.extend(position)
        sql += " ORDER BY created_at DESC, version_id DESC LIMIT %s"
        params.append(page_limit + 1)
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, tuple(params))
                rows = cur.fetchall()
        has_more = len(rows) > page_limit
        visible = rows[:page_limit]
        items: list[dict[str, Any]] = []
        for row in visible:
            payload = dict(_maybe_json(row[0]))
            payload["is_active"] = payload.get("version_id") == active_version_id
            items.append(payload)
        next_cursor = None
        if has_more and visible:
            created_at = visible[-1][1]
            created_text = created_at.isoformat() if hasattr(created_at, "isoformat") else str(created_at)
            next_cursor = encode_cursor(created_text, str(visible[-1][2]))
        return {"items": items, "next_cursor": next_cursor, "has_more": has_more}

    def save_rule_version_and_activate(
        self,
        version: dict[str, Any],
        snapshot: dict[str, Any],
        *,
        expected_revision: int,
        scope: str = "default",
    ) -> dict[str, Any] | None:
        version_id = str(version["version_id"])
        try:
            with self._connect() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        INSERT INTO rule_versions (
                            version_id, payload, created_at, parent_version_id
                        ) VALUES (%s, %s::jsonb, %s, %s)
                        ON CONFLICT (version_id) DO NOTHING
                        """,
                        (
                            version_id,
                            _json(version),
                            version["created_at"],
                            version.get("parent_version_id"),
                        ),
                    )
                    if expected_revision == 0:
                        cur.execute(
                            """
                            INSERT INTO rule_runtime_state (
                                scope, revision, payload, active_version_id, updated_at
                            ) VALUES (%s, 1, %s::jsonb, %s, now())
                            ON CONFLICT (tenant_id, scope) DO NOTHING
                            RETURNING revision
                            """,
                            (scope, _json(snapshot), version_id),
                        )
                    else:
                        cur.execute(
                            """
                            UPDATE rule_runtime_state
                            SET revision = revision + 1,
                                payload = %s::jsonb,
                                active_version_id = %s,
                                updated_at = now()
                            WHERE scope = %s AND revision = %s
                            RETURNING revision
                            """,
                            (_json(snapshot), version_id, scope, expected_revision),
                        )
                    row = cur.fetchone()
                    if row is None:
                        raise _RuleStateConflict()
                    return {
                        "revision": int(row[0]),
                        "active_version_id": version_id,
                    }
        except _RuleStateConflict:
            return None

    def save_rule_version_and_activate_with_audit(
        self,
        version: dict[str, Any],
        snapshot: dict[str, Any],
        *,
        expected_revision: int,
        audit_action: str,
        audit_resource_type: str,
        audit_resource_id: str,
        audit_detail: dict[str, Any] | None = None,
        actor_id: str | None = None,
        credential_id: str | None = None,
        request_id: str | None = None,
        request_method: str | None = None,
        request_path: str | None = None,
        scope: str = "default",
    ) -> dict[str, Any] | None:
        """Persist a verified version, activate it, and audit in one transaction."""
        version_id = str(version["version_id"])
        verify_rule_version_artifact(version, snapshot)
        try:
            with self._connect() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        INSERT INTO rule_versions (
                            version_id, payload, created_at, parent_version_id
                        ) VALUES (%s, %s::jsonb, %s, %s)
                        ON CONFLICT (version_id) DO NOTHING
                        """,
                        (
                            version_id,
                            _json(version),
                            version["created_at"],
                            version.get("parent_version_id"),
                        ),
                    )
                    if expected_revision == 0:
                        cur.execute(
                            """
                            INSERT INTO rule_runtime_state (
                                scope, revision, payload, active_version_id, updated_at
                            ) VALUES (%s, 1, %s::jsonb, %s, now())
                            ON CONFLICT (tenant_id, scope) DO NOTHING
                            RETURNING revision
                            """,
                            (scope, _json(snapshot), version_id),
                        )
                    else:
                        cur.execute(
                            """
                            UPDATE rule_runtime_state
                            SET revision = revision + 1,
                                payload = %s::jsonb,
                                active_version_id = %s,
                                updated_at = now()
                            WHERE scope = %s AND revision = %s
                            RETURNING revision
                            """,
                            (_json(snapshot), version_id, scope, expected_revision),
                        )
                    row = cur.fetchone()
                    if row is None:
                        raise _RuleStateConflict()
                    self._append_audit_with_cursor(
                        cur,
                        audit_action,
                        audit_resource_type,
                        audit_resource_id,
                        audit_detail or {},
                        actor_id=actor_id,
                        credential_id=credential_id,
                        request_id=request_id,
                        request_method=request_method,
                        request_path=request_path,
                    )
                    return {
                        "revision": int(row[0]),
                        "active_version_id": version_id,
                    }
        except _RuleStateConflict:
            return None

    def delete_rule_version_record(self, version_id: str, scope: str = "default") -> bool:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT active_version_id FROM rule_runtime_state WHERE scope = %s",
                    (scope,),
                )
                row = cur.fetchone()
                if row and row[0] == version_id:
                    return False
                cur.execute("DELETE FROM rule_versions WHERE version_id = %s", (version_id,))
                return bool(cur.rowcount)

    def delete_rule_version_record_with_audit(
        self,
        version_id: str,
        *,
        audit_action: str,
        audit_resource_type: str,
        audit_resource_id: str,
        audit_detail: dict[str, Any] | None = None,
        actor_id: str | None = None,
        credential_id: str | None = None,
        request_id: str | None = None,
        request_method: str | None = None,
        request_path: str | None = None,
        scope: str = "default",
    ) -> bool:
        """Delete a non-active rule version and append its audit atomically."""
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT version_id FROM rule_versions WHERE version_id = %s FOR UPDATE",
                    (version_id,),
                )
                if cur.fetchone() is None:
                    return False
                cur.execute(
                    "SELECT active_version_id FROM rule_runtime_state WHERE scope = %s FOR UPDATE",
                    (scope,),
                )
                row = cur.fetchone()
                if row and row[0] == version_id:
                    return False
                cur.execute(
                    "DELETE FROM rule_versions WHERE version_id = %s RETURNING version_id",
                    (version_id,),
                )
                if cur.fetchone() is None:  # guarded by the locked lookup above
                    raise _RuleStateConflict()
                self._append_audit_with_cursor(
                    cur,
                    audit_action,
                    audit_resource_type,
                    audit_resource_id,
                    audit_detail or {},
                    actor_id=actor_id,
                    credential_id=credential_id,
                    request_id=request_id,
                    request_method=request_method,
                    request_path=request_path,
                )
                return True

    def rollback_rule_runtime_with_audit(
        self,
        version_id: str,
        *,
        expected_revision: int,
        audit_action: str,
        audit_resource_type: str,
        audit_resource_id: str,
        audit_detail: dict[str, Any] | None = None,
        actor_id: str | None = None,
        credential_id: str | None = None,
        request_id: str | None = None,
        request_method: str | None = None,
        request_path: str | None = None,
        scope: str = "default",
    ) -> dict[str, Any] | None:
        """Verify and activate an existing version with compliance audit atomically."""
        try:
            with self._connect() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        "SELECT payload FROM rule_versions WHERE version_id = %s FOR SHARE",
                        (version_id,),
                    )
                    version_row = cur.fetchone()
                    if version_row is None:
                        raise _RuleStateConflict()
                    version = dict(_maybe_json(version_row[0]))
                    snapshot = version.get("snapshot")
                    if not isinstance(snapshot, dict):
                        verify_rule_version_artifact(version, {})
                        raise _RuleStateConflict()
                    verify_rule_version_artifact(version, snapshot)
                    cur.execute(
                        """
                        UPDATE rule_runtime_state
                        SET revision = revision + 1,
                            payload = %s::jsonb,
                            active_version_id = %s,
                            updated_at = now()
                        WHERE scope = %s AND revision = %s
                        RETURNING revision
                        """,
                        (_json(snapshot), version_id, scope, expected_revision),
                    )
                    state_row = cur.fetchone()
                    if state_row is None:
                        raise _RuleStateConflict()
                    self._append_audit_with_cursor(
                        cur,
                        audit_action,
                        audit_resource_type,
                        audit_resource_id,
                        audit_detail or {},
                        actor_id=actor_id,
                        credential_id=credential_id,
                        request_id=request_id,
                        request_method=request_method,
                        request_path=request_path,
                    )
                    return {
                        "revision": int(state_row[0]),
                        "active_version_id": version_id,
                        "snapshot": snapshot,
                    }
        except _RuleStateConflict:
            return None

    def accept_rule_candidate_and_activate(
        self,
        candidate_id: str,
        version: dict[str, Any],
        snapshot: dict[str, Any],
        *,
        expected_revision: int,
        scope: str = "default",
    ) -> dict[str, Any] | None:
        version_id = str(version["version_id"])
        try:
            with self._connect() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        UPDATE rule_candidates
                        SET status = 'accepted',
                            payload = jsonb_set(payload, '{status}', '"accepted"'::jsonb, true),
                            updated_at = now()
                        WHERE candidate_id = %s AND status = 'open'
                        RETURNING payload
                        """,
                        (candidate_id,),
                    )
                    candidate_row = cur.fetchone()
                    if candidate_row is None:
                        raise _RuleStateConflict()
                    cur.execute(
                        """
                        INSERT INTO rule_versions (
                            version_id, payload, created_at, parent_version_id
                        ) VALUES (%s, %s::jsonb, %s, %s)
                        ON CONFLICT (version_id) DO NOTHING
                        """,
                        (
                            version_id,
                            _json(version),
                            version["created_at"],
                            version.get("parent_version_id"),
                        ),
                    )
                    if expected_revision == 0:
                        cur.execute(
                            """
                            INSERT INTO rule_runtime_state (
                                scope, revision, payload, active_version_id, updated_at
                            ) VALUES (%s, 1, %s::jsonb, %s, now())
                            ON CONFLICT (tenant_id, scope) DO NOTHING
                            RETURNING revision
                            """,
                            (scope, _json(snapshot), version_id),
                        )
                    else:
                        cur.execute(
                            """
                            UPDATE rule_runtime_state
                            SET revision = revision + 1,
                                payload = %s::jsonb,
                                active_version_id = %s,
                                updated_at = now()
                            WHERE scope = %s AND revision = %s
                            RETURNING revision
                            """,
                            (_json(snapshot), version_id, scope, expected_revision),
                        )
                    state_row = cur.fetchone()
                    if state_row is None:
                        raise _RuleStateConflict()
                    return {
                        "candidate": _maybe_json(candidate_row[0]),
                        "revision": int(state_row[0]),
                        "active_version_id": version_id,
                    }
        except _RuleStateConflict:
            return None

    # -- autonomous iteration control plane -- #
    def create_iteration_run(self, run: dict[str, Any]) -> dict[str, Any]:
        payload = dict(run)
        with self._connect() as conn:
            with conn.cursor() as cur:
                return self._insert_iteration_run_with_cursor(cur, payload)

    def create_iteration_run_with_event_and_audit(
        self,
        run: dict[str, Any],
        event_type: str,
        event_detail: dict[str, Any],
        audit: dict[str, Any],
    ) -> dict[str, Any]:
        """Atomically create an iteration, its first event, and audit record."""
        payload = dict(run)
        with self._connect() as conn:
            with conn.cursor() as cur:
                created = self._insert_iteration_run_with_cursor(cur, payload)
                self._insert_iteration_event_with_cursor(
                    cur,
                    payload["iteration_id"],
                    event_type,
                    event_detail,
                )
                self._append_audit_record_with_cursor(cur, audit)
                return created

    @staticmethod
    def _insert_iteration_run_with_cursor(
        cur: Any,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        cur.execute(
            """
            INSERT INTO iteration_runs (
                iteration_id, candidate_id, mode, status,
                baseline_revision, target_version_id, proposer_actor, payload,
                created_at, updated_at
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s, %s)
            RETURNING payload
            """,
            (
                payload["iteration_id"],
                payload["candidate_id"],
                payload["mode"],
                payload["status"],
                payload["baseline_revision"],
                payload.get("target_version_id"),
                payload.get("proposer_actor"),
                _json(payload),
                payload["created_at"],
                payload["updated_at"],
            ),
        )
        return _maybe_json(cur.fetchone()[0])

    def get_iteration_run(self, iteration_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT payload FROM iteration_runs WHERE iteration_id = %s",
                    (iteration_id,),
                )
                row = cur.fetchone()
        return _maybe_json(row[0]) if row else None

    def list_iteration_runs(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT payload FROM iteration_runs ORDER BY created_at DESC LIMIT %s",
                    (max(1, min(limit, 500)),),
                )
                rows = cur.fetchall()
        return [_maybe_json(row[0]) for row in rows]

    def delete_iteration_run(
        self,
        iteration_id: str,
        *,
        audit_detail: dict[str, Any] | None = None,
        actor_id: str | None = None,
        credential_id: str | None = None,
    ) -> dict[str, Any] | None:
        """Delete a terminal iteration and its dependent control-plane records."""
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT payload, status
                    FROM iteration_runs
                    WHERE iteration_id = %s
                    FOR UPDATE
                    """,
                    (iteration_id,),
                )
                row = cur.fetchone()
                if row is None:
                    return None
                payload = _maybe_json(row[0])
                status = str(row[1])
                if status in {"pending", "evaluating"}:
                    raise ValueError("运行中的迭代不能删除")
                cur.execute("SELECT delete_iteration_canary_records(%s)", (iteration_id,))
                cur.execute("DELETE FROM iteration_approvals WHERE iteration_id = %s", (iteration_id,))
                cur.execute("DELETE FROM iteration_events WHERE iteration_id = %s", (iteration_id,))
                cur.execute(
                    "DELETE FROM iteration_runs WHERE iteration_id = %s RETURNING payload",
                    (iteration_id,),
                )
                deleted = cur.fetchone()
                if deleted is None:
                    return payload
                self._append_audit_with_cursor(
                    cur,
                    "iteration.delete",
                    "iteration",
                    iteration_id,
                    audit_detail or {},
                    actor_id=actor_id,
                    credential_id=credential_id,
                )
                return _maybe_json(deleted[0])

    def update_iteration_run_if_status(
        self,
        iteration_id: str,
        expected_status: str,
        updates: dict[str, Any],
    ) -> dict[str, Any] | None:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT payload FROM iteration_runs
                    WHERE iteration_id = %s AND status = %s
                    FOR UPDATE
                    """,
                    (iteration_id, expected_status),
                )
                row = cur.fetchone()
                if row is None:
                    return None
                payload = dict(_maybe_json(row[0]))
                payload.update(updates)
                payload["updated_at"] = datetime.now(timezone.utc).isoformat()
                cur.execute(
                    """
                    UPDATE iteration_runs
                    SET status = %s,
                        target_version_id = %s,
                        payload = %s::jsonb,
                        updated_at = %s
                    WHERE iteration_id = %s AND status = %s
                    RETURNING payload
                    """,
                    (
                        payload["status"],
                        payload.get("target_version_id"),
                        _json(payload),
                        payload["updated_at"],
                        iteration_id,
                        expected_status,
                    ),
                )
                result = cur.fetchone()
                return _maybe_json(result[0]) if result else None

    def add_iteration_event(
        self,
        iteration_id: str,
        event_type: str,
        detail: dict[str, Any] | None = None,
    ) -> None:
        with self._connect() as conn:
            with conn.cursor() as cur:
                self._insert_iteration_event_with_cursor(
                    cur, iteration_id, event_type, detail or {}
                )

    @staticmethod
    def _insert_iteration_event_with_cursor(
        cur: Any,
        iteration_id: str,
        event_type: str,
        detail: dict[str, Any],
    ) -> None:
        cur.execute(
            """
            INSERT INTO iteration_events (iteration_id, event_type, detail)
            VALUES (%s, %s, %s::jsonb)
            """,
            (iteration_id, event_type, _json(detail)),
        )

    def list_iteration_events(self, iteration_id: str) -> list[dict[str, Any]]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT id, event_type, detail, created_at
                    FROM iteration_events
                    WHERE iteration_id = %s
                    ORDER BY id ASC
                    """,
                    (iteration_id,),
                )
                rows = cur.fetchall()
        return [
            {
                "id": row[0],
                "event_type": row[1],
                "detail": _maybe_json(row[2]),
                "created_at": row[3].isoformat(),
            }
            for row in rows
        ]

    def list_iteration_approvals(self, iteration_id: str) -> list[dict[str, Any]]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT actor_id, artifact_sha256, created_at
                    FROM iteration_approvals
                    WHERE iteration_id = %s
                    ORDER BY created_at ASC, actor_id ASC
                    """,
                    (iteration_id,),
                )
                rows = cur.fetchall()
        return [
            {
                "actor_id": row[0],
                "artifact_sha256": row[1],
                "created_at": row[2].isoformat(),
            }
            for row in rows
        ]

    # -- observation-only canary deployments -- #
    def create_canary_deployment(self, deployment: dict[str, Any]) -> dict[str, Any]:
        payload = dict(deployment)
        try:
            with self._connect() as conn:
                with conn.cursor() as cur:
                    return self._insert_canary_deployment_with_cursor(cur, payload)
        except Exception as exc:
            if getattr(exc, "sqlstate", None) == "23505":
                raise ConflictError("该迭代已有活动 Canary") from exc
            raise

    def create_canary_deployment_with_event_and_audit(
        self,
        deployment: dict[str, Any],
        event_type: str,
        event_detail: dict[str, Any],
        audit: dict[str, Any],
    ) -> dict[str, Any]:
        """Create a Canary, its timeline event, and compliance audit atomically."""
        payload = dict(deployment)
        try:
            with self._connect() as conn:
                with conn.cursor() as cur:
                    created = self._insert_canary_deployment_with_cursor(cur, payload)
                    cur.execute(
                        """
                        INSERT INTO iteration_events (iteration_id, event_type, detail)
                        VALUES (%s, %s, %s::jsonb)
                        """,
                        (payload["iteration_id"], event_type, _json(event_detail)),
                    )
                    self._append_audit_record_with_cursor(cur, audit)
                    return created
        except Exception as exc:
            if getattr(exc, "sqlstate", None) == "23505":
                raise ConflictError("该迭代已有活动 Canary") from exc
            raise

    @staticmethod
    def _insert_canary_deployment_with_cursor(
        cur: Any,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        cur.execute(
            """
            INSERT INTO deployments (
                deployment_id, iteration_id, deployment_type, status,
                traffic_percent, min_observations, max_regression_rate,
                max_latency_increase_ms, observation_count,
                regression_count, failure_count, payload,
                created_at, updated_at
            ) VALUES (
                %s, %s, 'observation_canary', %s,
                %s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s, %s
            )
            RETURNING payload
            """,
            (
                payload["deployment_id"],
                payload["iteration_id"],
                payload["status"],
                payload["traffic_percent"],
                payload["min_observations"],
                payload["max_regression_rate"],
                payload["max_latency_increase_ms"],
                payload.get("observation_count", 0),
                payload.get("regression_count", 0),
                payload.get("failure_count", 0),
                _json(payload),
                payload["created_at"],
                payload["updated_at"],
            ),
        )
        return _maybe_json(cur.fetchone()[0])

    def get_canary_deployment(self, deployment_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT payload FROM deployments WHERE deployment_id = %s",
                    (deployment_id,),
                )
                row = cur.fetchone()
        return _maybe_json(row[0]) if row else None

    def list_canary_deployments(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT payload FROM deployments "
                    "ORDER BY created_at DESC LIMIT %s",
                    (max(1, min(int(limit), 500)),),
                )
                rows = cur.fetchall()
        return [_maybe_json(row[0]) for row in rows]

    def list_active_canary_deployments(self) -> list[dict[str, Any]]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT payload FROM deployments
                    WHERE status IN ('observing', 'ready')
                    ORDER BY created_at ASC
                    """
                )
                rows = cur.fetchall()
        return [_maybe_json(row[0]) for row in rows]

    def list_shadow_observations(
        self,
        deployment_id: str,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT report_id, routing_key_hash,
                           baseline_finding_count, candidate_finding_count,
                           added_findings, removed_findings,
                           baseline_latency_ms, candidate_latency_ms,
                           latency_delta_ms, regression, error_code,
                           detail, created_at
                    FROM shadow_observations
                    WHERE deployment_id = %s
                    ORDER BY created_at DESC, id DESC
                    LIMIT %s
                    """,
                    (deployment_id, max(1, min(int(limit), 500))),
                )
                rows = cur.fetchall()
        return [
            {
                "report_id": row[0],
                "routing_key_hash": row[1],
                "baseline_finding_count": row[2],
                "candidate_finding_count": row[3],
                "added_findings": _maybe_json(row[4]),
                "removed_findings": _maybe_json(row[5]),
                "baseline_latency_ms": row[6],
                "candidate_latency_ms": row[7],
                "latency_delta_ms": row[8],
                "regression": bool(row[9]),
                "error_code": row[10],
                "detail": _maybe_json(row[11]),
                "created_at": row[12].isoformat(),
            }
            for row in rows
        ]

    def record_shadow_observation(
        self,
        deployment_id: str,
        observation: dict[str, Any],
    ) -> dict[str, Any] | None:
        payload = dict(observation)
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT iteration_id, status, min_observations,
                           max_regression_rate, observation_count,
                           regression_count, failure_count, payload
                    FROM deployments
                    WHERE deployment_id = %s
                      AND status IN ('observing', 'ready')
                    FOR UPDATE
                    """,
                    (deployment_id,),
                )
                deployment_row = cur.fetchone()
                if deployment_row is None:
                    return None
                deployment = dict(_maybe_json(deployment_row[7]))
                cur.execute(
                    """
                    INSERT INTO shadow_observations (
                        deployment_id, report_id, routing_key_hash,
                        baseline_finding_count, candidate_finding_count,
                        added_findings, removed_findings,
                        baseline_latency_ms, candidate_latency_ms,
                        latency_delta_ms, regression, error_code, detail
                    ) VALUES (
                        %s, %s, %s, %s, %s, %s::jsonb, %s::jsonb,
                        %s, %s, %s, %s, %s, %s::jsonb
                    )
                    ON CONFLICT (tenant_id, deployment_id, routing_key_hash)
                    DO NOTHING
                    RETURNING id, created_at
                    """,
                    (
                        deployment_id,
                        payload["report_id"],
                        payload["routing_key_hash"],
                        payload.get("baseline_finding_count", 0),
                        payload.get("candidate_finding_count", 0),
                        _json(payload.get("added_findings", [])),
                        _json(payload.get("removed_findings", [])),
                        payload.get("baseline_latency_ms"),
                        payload.get("candidate_latency_ms", 0.0),
                        payload.get("latency_delta_ms"),
                        bool(payload.get("regression")),
                        payload.get("error_code"),
                        _json(payload.get("detail", {})),
                    ),
                )
                inserted = cur.fetchone()
                if inserted is None:
                    return {"recorded": False, "deployment": deployment}

                observation_count = int(deployment_row[4]) + 1
                regression_count = int(deployment_row[5]) + int(
                    bool(payload.get("regression"))
                )
                failure_count = int(deployment_row[6]) + int(
                    bool(payload.get("error_code"))
                )
                regression_rate = regression_count / observation_count
                previous_status = str(deployment_row[1])
                if observation_count < int(deployment_row[2]):
                    status = "observing"
                elif regression_rate > float(deployment_row[3]):
                    status = "rollback_recommended"
                else:
                    status = "ready"
                updated_at = datetime.now(timezone.utc).isoformat()
                deployment.update(
                    {
                        "status": status,
                        "observation_count": observation_count,
                        "regression_count": regression_count,
                        "failure_count": failure_count,
                        "regression_rate": regression_rate,
                        "updated_at": updated_at,
                    }
                )
                cur.execute(
                    """
                    UPDATE deployments
                    SET status = %s,
                        observation_count = %s,
                        regression_count = %s,
                        failure_count = %s,
                        payload = %s::jsonb,
                        updated_at = %s
                    WHERE deployment_id = %s
                    RETURNING payload
                    """,
                    (
                        status,
                        observation_count,
                        regression_count,
                        failure_count,
                        _json(deployment),
                        updated_at,
                        deployment_id,
                    ),
                )
                updated = _maybe_json(cur.fetchone()[0])
                if (
                    status == "rollback_recommended"
                    and previous_status != "rollback_recommended"
                ):
                    cur.execute(
                        """
                        INSERT INTO iteration_events (iteration_id, event_type, detail)
                        VALUES (
                            %s,
                            'iteration.canary.rollback_recommended',
                            %s::jsonb
                        )
                        """,
                        (
                            deployment_row[0],
                            _json(
                                {
                                    "deployment_id": deployment_id,
                                    "observation_count": observation_count,
                                    "regression_count": regression_count,
                                    "regression_rate": regression_rate,
                                    "threshold": float(deployment_row[3]),
                                }
                            ),
                        ),
                    )
                payload["created_at"] = inserted[1].isoformat()
                return {
                    "recorded": True,
                    "deployment": updated,
                    "observation": payload,
                }

    def get_iteration_canary_gate(self, iteration_id: str) -> dict[str, Any]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT status FROM deployments "
                    "WHERE iteration_id = %s "
                    "ORDER BY created_at DESC LIMIT 1",
                    (iteration_id,),
                )
                statuses = [str(row[0]) for row in cur.fetchall()]
        return {
            "has_canary": bool(statuses),
            "passed": bool(statuses) and all(status == "ready" for status in statuses),
            "statuses": statuses,
        }

    def promote_iteration_and_candidate(
        self,
        iteration_id: str,
        *,
        expected_status: str,
        candidate_id: str,
        version: dict[str, Any],
        snapshot: dict[str, Any],
        expected_revision: int,
        actor: str,
        artifact_sha256: str,
        credential_id: str | None = None,
        audit_detail: dict[str, Any] | None = None,
        scope: str = "default",
    ) -> dict[str, Any] | None:
        version_id = str(version["version_id"])
        try:
            with self._connect() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        SELECT payload, proposer_actor FROM iteration_runs
                        WHERE iteration_id = %s AND status = %s
                        FOR UPDATE
                        """,
                        (iteration_id, expected_status),
                    )
                    iteration_row = cur.fetchone()
                    if iteration_row is None:
                        raise _RuleStateConflict()
                    iteration = dict(_maybe_json(iteration_row[0]))
                    if str(iteration.get("candidate_id") or "") != str(candidate_id):
                        raise _RuleStateConflict()
                    evaluated_sha256 = str(
                        dict(iteration.get("result") or {}).get("artifact_sha256") or ""
                    )
                    if not evaluated_sha256 or evaluated_sha256 != artifact_sha256:
                        raise _RuleStateConflict()
                    evaluated_snapshot = dict(
                        dict(iteration.get("artifacts") or {}).get("candidate_snapshot") or {}
                    )
                    if not evaluated_snapshot or _payload_sha256(evaluated_snapshot) != artifact_sha256:
                        raise _RuleStateConflict()
                    evaluation_artifact = dict(
                        dict(iteration.get("artifacts") or {}).get("evaluation_artifact") or {}
                    )
                    evaluation_artifact_sha256 = str(
                        dict(iteration.get("result") or {}).get(
                            "evaluation_artifact_sha256"
                        )
                        or ""
                    )
                    if (
                        not evaluation_artifact
                        or not evaluation_artifact_sha256
                        or _payload_sha256(evaluation_artifact) != evaluation_artifact_sha256
                    ):
                        raise _RuleStateConflict()
                    if int(iteration.get("baseline_revision", -1)) != int(expected_revision):
                        raise _RuleStateConflict()
                    if int(version.get("base_revision", -1)) != int(expected_revision):
                        raise _RuleStateConflict()
                    if str(version.get("iteration_id") or "") != iteration_id:
                        raise _RuleStateConflict()
                    if version.get("parent_version_id") != iteration.get("baseline_version_id"):
                        raise _RuleStateConflict()
                    if version.get("evaluation_artifact_sha256") != evaluation_artifact_sha256:
                        raise _RuleStateConflict()
                    expected_promoted_snapshot = dict(evaluated_snapshot)
                    expected_promoted_snapshot["version"] = version_id
                    if _canonical_json(snapshot) != _canonical_json(expected_promoted_snapshot):
                        raise _RuleStateConflict()
                    if _canonical_json(version.get("snapshot")) != _canonical_json(snapshot):
                        raise _RuleStateConflict()
                    artifact_identity = verify_rule_version_artifact(version, snapshot)
                    cur.execute(
                        """
                        SELECT payload, created_by FROM rule_candidates
                        WHERE candidate_id = %s AND status = 'open'
                        FOR UPDATE
                        """,
                        (candidate_id,),
                    )
                    candidate_locked = cur.fetchone()
                    if candidate_locked is None:
                        raise _RuleStateConflict()
                    candidate_payload = dict(_maybe_json(candidate_locked[0]))
                    proposer_actor = (
                        iteration_row[1]
                        or iteration.get("proposer_actor")
                        or candidate_locked[1]
                        or candidate_payload.get("created_by")
                    )
                    if proposer_actor and str(proposer_actor) == actor:
                        raise _RuleStateConflict()
                    cur.execute(
                        """
                        INSERT INTO iteration_approvals (
                            iteration_id, actor_id, artifact_sha256
                        ) VALUES (%s, %s, %s)
                        ON CONFLICT (iteration_id, actor_id, artifact_sha256) DO NOTHING
                        """,
                        (iteration_id, actor, artifact_sha256),
                    )
                    cur.execute(
                        """
                        SELECT 1 FROM iteration_approvals
                        WHERE iteration_id = %s
                          AND artifact_sha256 = %s
                          AND actor_id <> COALESCE(%s::text, '')
                        LIMIT 1
                        """,
                        (iteration_id, artifact_sha256, proposer_actor),
                    )
                    if cur.fetchone() is None:
                        raise _RuleStateConflict()
                    cur.execute(
                        """
                        UPDATE rule_candidates
                        SET status = 'accepted',
                            payload = jsonb_set(payload, '{status}', '"accepted"'::jsonb, true),
                            updated_at = now()
                        WHERE candidate_id = %s AND status = 'open'
                        RETURNING payload
                        """,
                        (candidate_id,),
                    )
                    candidate_row = cur.fetchone()
                    if candidate_row is None:
                        raise _RuleStateConflict()
                    self._insert_rule_version_idempotently(cur, version)
                    if expected_revision == 0:
                        cur.execute(
                            """
                            INSERT INTO rule_runtime_state (
                                scope, revision, payload, active_version_id, updated_at
                            ) VALUES (%s, 1, %s::jsonb, %s, now())
                            ON CONFLICT (tenant_id, scope) DO NOTHING
                            RETURNING revision
                            """,
                            (scope, _json(snapshot), version_id),
                        )
                    else:
                        cur.execute(
                            """
                            UPDATE rule_runtime_state
                            SET revision = revision + 1,
                                payload = %s::jsonb,
                                active_version_id = %s,
                                updated_at = now()
                            WHERE scope = %s AND revision = %s
                            RETURNING revision
                            """,
                            (_json(snapshot), version_id, scope, expected_revision),
                        )
                    state_row = cur.fetchone()
                    if state_row is None:
                        raise _RuleStateConflict()
                    promoted_at = datetime.now(timezone.utc).isoformat()
                    iteration.update(
                        {
                            "status": "promoted",
                            "target_version_id": version_id,
                            "approved_by": actor,
                            "promoted_at": promoted_at,
                            "updated_at": promoted_at,
                            "artifact_manifest_sha256": artifact_identity["manifest_sha256"],
                            "artifact_signature_status": artifact_identity["status"],
                            "artifact_key_id": artifact_identity["key_id"],
                        }
                    )
                    cur.execute(
                        """
                        UPDATE iteration_runs
                        SET status = 'promoted',
                            target_version_id = %s,
                            payload = %s::jsonb,
                            updated_at = %s
                        WHERE iteration_id = %s AND status = %s
                        RETURNING payload
                        """,
                        (
                            version_id,
                            _json(iteration),
                            promoted_at,
                            iteration_id,
                            expected_status,
                        ),
                    )
                    updated_iteration = cur.fetchone()
                    if updated_iteration is None:
                        raise _RuleStateConflict()
                    cur.execute(
                        """
                        INSERT INTO iteration_events (iteration_id, event_type, detail)
                        VALUES (%s, 'iteration.promoted', %s::jsonb)
                        """,
                        (
                            iteration_id,
                            _json(
                                {
                                    "actor": actor,
                                    "version_id": version_id,
                                    "runtime_revision": int(state_row[0]),
                                    "artifact_manifest_sha256": artifact_identity["manifest_sha256"],
                                }
                            ),
                        ),
                    )
                    compliance_detail = dict(audit_detail or {})
                    compliance_detail.update(
                        {
                            "candidate_id": candidate_id,
                            "status": "promoted",
                            "target_version_id": version_id,
                            "artifact_sha256": artifact_sha256,
                            "artifact_manifest_sha256": artifact_identity["manifest_sha256"],
                            "artifact_signature_status": artifact_identity["status"],
                            "artifact_key_id": artifact_identity["key_id"],
                            "runtime_revision": int(state_row[0]),
                        }
                    )
                    self._append_audit_with_cursor(
                        cur,
                        "iteration.approve",
                        "iteration",
                        iteration_id,
                        compliance_detail,
                        actor_id=actor,
                        credential_id=credential_id,
                    )
                    return {
                        "iteration": _maybe_json(updated_iteration[0]),
                        "candidate": _maybe_json(candidate_row[0]),
                        "revision": int(state_row[0]),
                    }
        except _RuleStateConflict:
            return None

    def rollback_iteration_run(
        self,
        iteration_id: str,
        *,
        version: dict[str, Any],
        snapshot: dict[str, Any],
        expected_revision: int,
        actor: str,
        reason: str,
        credential_id: str | None = None,
        audit_detail: dict[str, Any] | None = None,
        scope: str = "default",
    ) -> dict[str, Any] | None:
        version_id = str(version["version_id"])
        try:
            with self._connect() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        SELECT payload FROM iteration_runs
                        WHERE iteration_id = %s AND status = 'promoted'
                        FOR UPDATE
                        """,
                        (iteration_id,),
                    )
                    iteration_row = cur.fetchone()
                    if iteration_row is None:
                        raise _RuleStateConflict()
                    iteration = dict(_maybe_json(iteration_row[0]))
                    target_version_id = str(iteration.get("target_version_id") or "")
                    if not target_version_id:
                        raise _RuleStateConflict()
                    baseline_snapshot = dict(
                        dict(iteration.get("artifacts") or {}).get("baseline_snapshot") or {}
                    )
                    expected_rollback_snapshot = dict(baseline_snapshot)
                    expected_rollback_snapshot["version"] = version_id
                    if (
                        not baseline_snapshot
                        or _canonical_json(snapshot) != _canonical_json(expected_rollback_snapshot)
                        or _canonical_json(version.get("snapshot")) != _canonical_json(snapshot)
                    ):
                        raise _RuleStateConflict()
                    if int(version.get("base_revision", -1)) != int(expected_revision):
                        raise _RuleStateConflict()
                    if str(version.get("iteration_id") or "") != iteration_id:
                        raise _RuleStateConflict()
                    if str(version.get("parent_version_id") or "") != target_version_id:
                        raise _RuleStateConflict()
                    if version.get("evaluation_artifact_sha256") != (
                        dict(iteration.get("result") or {}).get(
                            "evaluation_artifact_sha256"
                        )
                        or None
                    ):
                        raise _RuleStateConflict()
                    artifact_identity = verify_rule_version_artifact(version, snapshot)
                    self._insert_rule_version_idempotently(cur, version)
                    cur.execute(
                        """
                        UPDATE rule_runtime_state
                        SET revision = revision + 1,
                            payload = %s::jsonb,
                            active_version_id = %s,
                            updated_at = now()
                        WHERE scope = %s AND revision = %s
                          AND active_version_id = %s
                        RETURNING revision
                        """,
                        (
                            _json(snapshot),
                            version_id,
                            scope,
                            expected_revision,
                            target_version_id,
                        ),
                    )
                    state_row = cur.fetchone()
                    if state_row is None:
                        raise _RuleStateConflict()
                    rolled_back_at = datetime.now(timezone.utc).isoformat()
                    iteration.update(
                        {
                            "status": "rolled_back",
                            "rollback_version_id": version_id,
                            "rollback_actor": actor,
                            "rollback_reason": reason,
                            "rolled_back_at": rolled_back_at,
                            "updated_at": rolled_back_at,
                            "rollback_artifact_manifest_sha256": artifact_identity["manifest_sha256"],
                            "rollback_artifact_signature_status": artifact_identity["status"],
                            "rollback_artifact_key_id": artifact_identity["key_id"],
                        }
                    )
                    cur.execute(
                        """
                        UPDATE iteration_runs
                        SET status = 'rolled_back',
                            payload = %s::jsonb,
                            updated_at = %s
                        WHERE iteration_id = %s AND status = 'promoted'
                        RETURNING payload
                        """,
                        (_json(iteration), rolled_back_at, iteration_id),
                    )
                    updated = cur.fetchone()
                    if updated is None:
                        raise _RuleStateConflict()
                    cur.execute(
                        """
                        INSERT INTO iteration_events (iteration_id, event_type, detail)
                        VALUES (%s, 'iteration.rolled_back', %s::jsonb)
                        """,
                        (
                            iteration_id,
                            _json(
                                {
                                    "actor": actor,
                                    "reason": reason,
                                    "version_id": version_id,
                                    "runtime_revision": int(state_row[0]),
                                    "artifact_manifest_sha256": artifact_identity["manifest_sha256"],
                                }
                            ),
                        ),
                    )
                    compliance_detail = dict(audit_detail or {})
                    compliance_detail.update(
                        {
                            "reason": reason,
                            "status": "rolled_back",
                            "rollback_version_id": version_id,
                            "artifact_manifest_sha256": artifact_identity["manifest_sha256"],
                            "artifact_signature_status": artifact_identity["status"],
                            "artifact_key_id": artifact_identity["key_id"],
                            "runtime_revision": int(state_row[0]),
                        }
                    )
                    self._append_audit_with_cursor(
                        cur,
                        "iteration.rollback",
                        "iteration",
                        iteration_id,
                        compliance_detail,
                        actor_id=actor,
                        credential_id=credential_id,
                    )
                    return {
                        "iteration": _maybe_json(updated[0]),
                        "revision": int(state_row[0]),
                    }
        except _RuleStateConflict:
            return None

    def add_audit(
        self,
        action: str,
        resource_type: str,
        resource_id: str,
        detail: dict[str, Any] | None = None,
    ) -> AuditLogEntry:
        payload = detail or {}
        return self.append_audit(
            action,
            resource_type,
            resource_id,
            payload,
            actor_id=_optional_text(payload.get("actor_id")),
            credential_id=_optional_text(payload.get("credential_id")),
            request_id=_optional_text(payload.get("request_id")),
            request_method=_optional_text(payload.get("request_method")),
            request_path=_optional_text(payload.get("request_path")),
        )

    def append_audit(
        self,
        action: str,
        resource_type: str,
        resource_id: str,
        detail: dict[str, Any] | None = None,
        *,
        actor_id: str | None = None,
        credential_id: str | None = None,
        request_id: str | None = None,
        request_method: str | None = None,
        request_path: str | None = None,
    ) -> AuditLogEntry:
        payload = detail or {}
        with self._connect() as conn:
            with conn.cursor() as cur:
                row = self._append_audit_with_cursor(
                    cur,
                    action,
                    resource_type,
                    resource_id,
                    payload,
                    actor_id=actor_id,
                    credential_id=credential_id,
                    request_id=request_id,
                    request_method=request_method,
                    request_path=request_path,
                )
        return self._audit_entry_from_row(row)

    def _append_audit_with_cursor(
        self,
        cur: Any,
        action: str,
        resource_type: str,
        resource_id: str,
        detail: dict[str, Any] | None = None,
        *,
        actor_id: str | None = None,
        credential_id: str | None = None,
        request_id: str | None = None,
        request_method: str | None = None,
        request_path: str | None = None,
    ) -> Any:
        """Append using an existing transaction; failures must abort its caller."""
        try:
            cur.execute(
                """
                SELECT id, tenant_id, tenant_sequence, prev_hash, event_hash,
                       action, resource_type, resource_id, detail,
                       actor_id, credential_id, request_id, request_method,
                       request_path, created_at
                FROM append_audit_event(
                    %s, %s, %s, %s::jsonb, %s, %s, %s, %s, %s
                )
                """,
                (
                    action,
                    resource_type,
                    resource_id,
                    _json(detail or {}),
                    actor_id,
                    credential_id,
                    request_id,
                    request_method,
                    request_path,
                ),
            )
            row = cur.fetchone()
            if row is None:
                raise RuntimeError("append_audit_event returned no row")
            return row
        except AuditWriteError:
            raise
        except Exception as exc:
            raise AuditWriteError(
                "关键审计日志写入失败，状态变更已回滚"
            ) from exc

    def _append_audit_record_with_cursor(
        self,
        cur: Any,
        audit: dict[str, Any],
    ) -> Any:
        return self._append_audit_with_cursor(
            cur,
            audit["action"],
            audit["resource_type"],
            audit["resource_id"],
            audit.get("detail") or {},
            actor_id=audit.get("actor_id"),
            credential_id=audit.get("credential_id"),
            request_id=audit.get("request_id"),
            request_method=audit.get("request_method"),
            request_path=audit.get("request_path"),
        )

    @staticmethod
    def _audit_entry_from_row(row: Any) -> AuditLogEntry:
        return AuditLogEntry(
            id=row[0],
            tenant_id=row[1],
            tenant_sequence=row[2],
            prev_hash=row[3],
            event_hash=row[4],
            action=row[5],
            resource_type=row[6],
            resource_id=row[7],
            detail=_maybe_json(row[8]),
            actor_id=row[9],
            credential_id=row[10],
            request_id=row[11],
            request_method=row[12],
            request_path=row[13],
            created_at=row[14],
        )

    def list_audit_logs(self, limit: int = 50) -> list[AuditLogEntry]:
        limit = max(1, min(int(limit), 500))
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT id, tenant_id, tenant_sequence, prev_hash, event_hash,
                           action, resource_type, resource_id, detail,
                           actor_id, credential_id, request_id, request_method,
                           request_path, created_at
                    FROM audit_logs ORDER BY tenant_sequence DESC LIMIT %s
                    """,
                    (limit,),
                )
                rows = cur.fetchall()
        return [
            AuditLogEntry(
                id=row[0],
                tenant_id=row[1],
                tenant_sequence=row[2],
                prev_hash=row[3],
                event_hash=row[4],
                action=row[5],
                resource_type=row[6],
                resource_id=row[7],
                detail=_maybe_json(row[8]),
                actor_id=row[9],
                credential_id=row[10],
                request_id=row[11],
                request_method=row[12],
                request_path=row[13],
                created_at=row[14],
            )
            for row in rows
        ]

    def verify_audit_chain(self) -> dict[str, Any]:
        """Recompute this tenant's full chain and compare its locked head."""
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT tenant_sequence, prev_hash, event_hash,
                           compute_audit_event_hash(
                               tenant_id, tenant_sequence, prev_hash, action,
                               resource_type, resource_id, detail, actor_id,
                               credential_id, request_id, request_method,
                               request_path, created_at
                           ) AS computed_hash
                    FROM audit_logs
                    ORDER BY tenant_sequence
                    """
                )
                rows = cur.fetchall()
                cur.execute(
                    """
                    SELECT last_sequence, last_event_hash
                    FROM audit_chain_heads
                    WHERE tenant_id = current_setting('app.tenant_id', true)
                    """
                )
                head = cur.fetchone()

        errors: list[str] = []
        expected_sequence = 1
        expected_previous = "0" * 64
        for sequence, previous_hash, event_hash, computed_hash in rows:
            if sequence != expected_sequence:
                errors.append(
                    f"sequence gap: expected {expected_sequence}, found {sequence}"
                )
            if previous_hash != expected_previous:
                errors.append(f"previous hash mismatch at sequence {sequence}")
            if event_hash != computed_hash:
                errors.append(f"event hash mismatch at sequence {sequence}")
            expected_sequence = sequence + 1
            expected_previous = event_hash

        expected_head = (len(rows), expected_previous)
        actual_head = tuple(head) if head else (0, "0" * 64)
        if actual_head != expected_head:
            errors.append(
                "chain head mismatch: "
                f"expected {expected_head[0]}:{expected_head[1]}, "
                f"found {actual_head[0]}:{actual_head[1]}"
            )
        return {
            "tenant_id": self.tenant_id,
            "valid": not errors,
            "event_count": len(rows),
            "last_sequence": actual_head[0],
            "last_event_hash": actual_head[1],
            "errors": errors,
        }


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)


def _canonical_json(value: Any) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )


def _payload_sha256(value: Any) -> str:
    return hashlib.sha256(_canonical_json(value).encode("utf-8")).hexdigest()


def _maybe_json(value: Any) -> Any:
    if isinstance(value, str):
        return json.loads(value)
    return value


def _optional_text(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _job_from_row(row) -> ReviewJob:
    return ReviewJob(
        job_id=row[0],
        status=row[1],
        filename=row[2],
        payload_path=row[3],
        use_span_extraction=bool(row[4]),
        review_perspective=row[5],
        report_id=row[6],
        error=row[7],
        attempts=row[8],
        max_attempts=row[9],
        next_run_at=row[10],
        last_error_code=row[11],
        last_error_at=row[12],
        dead_lettered_at=row[13],
        lease_owner=row[14],
        lease_expires_at=row[15],
        heartbeat_at=row[16],
        created_at=row[17],
        updated_at=row[18],
    )
