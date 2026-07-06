"""PostgreSQL-backed platform store.

Uses psycopg 3 and JSONB payloads for reports. The store owns schema creation
for the current app version so local deployments can bootstrap with only a
DATABASE_URL.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from app.models import AuditLogEntry, ReviewJob, ReviewReport


class PostgresStore:
    """Persistent store for reports, async jobs, and audit logs."""

    def __init__(self, database_url: str) -> None:
        if not database_url:
            raise ValueError("DATABASE_URL is required for PostgresStore")
        self.database_url = database_url
        self._ensure_schema()

    def _connect(self):
        try:
            import psycopg
        except ModuleNotFoundError as e:  # pragma: no cover - environment guard
            raise RuntimeError(
                "psycopg is required for PostgreSQL storage. "
                "Install dependencies with: pip install -r requirements.txt"
            ) from e

        return psycopg.connect(self.database_url)

    def _ensure_schema(self) -> None:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    CREATE TABLE IF NOT EXISTS reports (
                        report_id TEXT PRIMARY KEY,
                        contract_name TEXT NOT NULL,
                        contract_type TEXT NOT NULL,
                        created_at TIMESTAMPTZ NOT NULL,
                        summary JSONB NOT NULL,
                        payload JSONB NOT NULL,
                        updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
                    )
                    """
                )
                cur.execute(
                    """
                    CREATE TABLE IF NOT EXISTS review_jobs (
                        job_id TEXT PRIMARY KEY,
                        status TEXT NOT NULL,
                        filename TEXT NOT NULL,
                        payload_path TEXT,
                        use_span_extraction BOOLEAN NOT NULL DEFAULT false,
                        report_id TEXT,
                        error TEXT,
                        created_at TIMESTAMPTZ NOT NULL,
                        updated_at TIMESTAMPTZ NOT NULL
                    )
                    """
                )
                cur.execute(
                    "ALTER TABLE review_jobs ADD COLUMN IF NOT EXISTS payload_path TEXT"
                )
                cur.execute(
                    "ALTER TABLE review_jobs ADD COLUMN IF NOT EXISTS use_span_extraction BOOLEAN NOT NULL DEFAULT false"
                )
                cur.execute(
                    """
                    CREATE TABLE IF NOT EXISTS audit_logs (
                        id BIGSERIAL PRIMARY KEY,
                        action TEXT NOT NULL,
                        resource_type TEXT NOT NULL,
                        resource_id TEXT NOT NULL,
                        detail JSONB NOT NULL DEFAULT '{}'::jsonb,
                        created_at TIMESTAMPTZ NOT NULL DEFAULT now()
                    )
                    """
                )

    def save_report(self, report: ReviewReport) -> None:
        payload = _json(report.model_dump(mode="json"))
        summary = _json(report.summary.model_dump(mode="json"))
        now = datetime.now(timezone.utc)
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO reports (
                        report_id, contract_name, contract_type,
                        created_at, summary, payload, updated_at
                    )
                    VALUES (%s, %s, %s, %s, %s::jsonb, %s::jsonb, %s)
                    ON CONFLICT (report_id) DO UPDATE SET
                        contract_name = EXCLUDED.contract_name,
                        contract_type = EXCLUDED.contract_type,
                        created_at = EXCLUDED.created_at,
                        summary = EXCLUDED.summary,
                        payload = EXCLUDED.payload,
                        updated_at = EXCLUDED.updated_at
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

    def save_job(self, job: ReviewJob) -> None:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO review_jobs (
                        job_id, status, filename, payload_path, use_span_extraction, report_id, error, created_at, updated_at
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                    ON CONFLICT (job_id) DO UPDATE SET
                        status = EXCLUDED.status,
                        filename = EXCLUDED.filename,
                        payload_path = EXCLUDED.payload_path,
                        use_span_extraction = EXCLUDED.use_span_extraction,
                        report_id = EXCLUDED.report_id,
                        error = EXCLUDED.error,
                        updated_at = EXCLUDED.updated_at
                    """,
                    (
                        job.job_id,
                        job.status.value,
                        job.filename,
                        job.payload_path,
                        job.use_span_extraction,
                        job.report_id,
                        job.error,
                        job.created_at,
                        job.updated_at,
                    ),
                )

    def get_job(self, job_id: str) -> ReviewJob | None:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT job_id, status, filename, payload_path, use_span_extraction, report_id, error, created_at, updated_at
                    FROM review_jobs WHERE job_id = %s
                    """,
                    (job_id,),
                )
                row = cur.fetchone()
        if not row:
            return None
        return ReviewJob(
            job_id=row[0],
            status=row[1],
            filename=row[2],
            payload_path=row[3],
            use_span_extraction=bool(row[4]),
            report_id=row[5],
            error=row[6],
            created_at=row[7],
            updated_at=row[8],
        )

    def list_jobs(self, status: str | None = None) -> list[ReviewJob]:
        sql = """
            SELECT job_id, status, filename, payload_path, use_span_extraction, report_id, error, created_at, updated_at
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
        return [
            ReviewJob(
                job_id=row[0],
                status=row[1],
                filename=row[2],
                payload_path=row[3],
                use_span_extraction=bool(row[4]),
                report_id=row[5],
                error=row[6],
                created_at=row[7],
                updated_at=row[8],
            )
            for row in rows
        ]

    def add_audit(
        self,
        action: str,
        resource_type: str,
        resource_id: str,
        detail: dict[str, Any] | None = None,
    ) -> AuditLogEntry:
        payload = detail or {}
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO audit_logs (action, resource_type, resource_id, detail)
                    VALUES (%s, %s, %s, %s::jsonb)
                    RETURNING id, created_at
                    """,
                    (action, resource_type, resource_id, _json(payload)),
                )
                row = cur.fetchone()
        return AuditLogEntry(
            id=row[0],
            action=action,
            resource_type=resource_type,
            resource_id=resource_id,
            detail=payload,
            created_at=row[1],
        )

    def list_audit_logs(self, limit: int = 50) -> list[AuditLogEntry]:
        limit = max(1, min(int(limit), 500))
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT id, action, resource_type, resource_id, detail, created_at
                    FROM audit_logs ORDER BY id DESC LIMIT %s
                    """,
                    (limit,),
                )
                rows = cur.fetchall()
        return [
            AuditLogEntry(
                id=row[0],
                action=row[1],
                resource_type=row[2],
                resource_id=row[3],
                detail=_maybe_json(row[4]),
                created_at=row[5],
            )
            for row in rows
        ]


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)


def _maybe_json(value: Any) -> Any:
    if isinstance(value, str):
        return json.loads(value)
    return value
