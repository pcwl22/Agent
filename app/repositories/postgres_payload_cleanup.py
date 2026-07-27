"""PostgreSQL repository for durable job payload cleanup work."""
from __future__ import annotations

from datetime import datetime
from typing import Any, Callable, ContextManager


class PostgresPayloadCleanupRepository:
    def __init__(self, connect: Callable[[], ContextManager[Any]]) -> None:
        self._connect = connect

    def list_terminal_job_payloads(self, limit: int = 100) -> list[tuple[str, str]]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT job_id, payload_path
                    FROM review_jobs
                    WHERE status IN ('succeeded', 'failed')
                      AND payload_path IS NOT NULL
                    ORDER BY updated_at ASC, job_id ASC
                    LIMIT %s
                    """,
                    (max(0, int(limit)),),
                )
                return [(str(row[0]), str(row[1])) for row in cur.fetchall()]

    def mark_terminal_job_payload_cleaned(self, job_id: str, payload_path: str) -> bool:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE review_jobs
                    SET payload_path = NULL
                    WHERE job_id = %s
                      AND payload_path = %s
                      AND status IN ('succeeded', 'failed')
                    """,
                    (job_id, payload_path),
                )
                return bool(cur.rowcount)

    def list_cleanups(self, limit: int = 100) -> list[tuple[str, str]]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT cleanup_id, payload_path
                    FROM job_payload_cleanups
                    WHERE next_attempt_at <= now()
                    ORDER BY next_attempt_at ASC, created_at ASC, cleanup_id ASC
                    LIMIT %s
                    """,
                    (max(0, int(limit)),),
                )
                return [(str(row[0]), str(row[1])) for row in cur.fetchall()]

    def complete_cleanup(self, cleanup_id: str) -> bool:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "DELETE FROM job_payload_cleanups WHERE cleanup_id = %s",
                    (cleanup_id,),
                )
                return bool(cur.rowcount)

    def complete_cleanup_by_path(self, payload_path: str) -> int:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "DELETE FROM job_payload_cleanups WHERE payload_path = %s",
                    (payload_path,),
                )
                return int(cur.rowcount)

    def fail_cleanup(self, cleanup_id: str, error: str) -> bool:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE job_payload_cleanups
                    SET attempts = attempts + 1,
                        last_error = %s,
                        next_attempt_at = now() + make_interval(
                            secs => LEAST(3600, 5 * (2 ^ LEAST(attempts, 9)))::integer
                        ),
                        updated_at = now()
                    WHERE cleanup_id = %s
                    """,
                    (str(error)[:500], cleanup_id),
                )
                return bool(cur.rowcount)

    @staticmethod
    def enqueue_report_payloads_with_cursor(cur: Any, report_id: str) -> None:
        cur.execute(
            """
            INSERT INTO job_payload_cleanups (
                tenant_id, cleanup_id, payload_path, report_id
            )
            SELECT tenant_id, job_id, payload_path, report_id
            FROM review_jobs
            WHERE report_id = %s AND payload_path IS NOT NULL
            ON CONFLICT (tenant_id, cleanup_id) DO UPDATE
            SET payload_path = EXCLUDED.payload_path,
                report_id = EXCLUDED.report_id,
                next_attempt_at = now(),
                updated_at = now()
            """,
            (report_id,),
        )

    @staticmethod
    def enqueue_dead_letter_with_cursor(cur: Any, job_id: str) -> None:
        cur.execute(
            """
            INSERT INTO job_payload_cleanups (
                tenant_id, cleanup_id, payload_path, report_id
            )
            SELECT tenant_id, job_id, payload_path, report_id
            FROM review_jobs
            WHERE job_id = %s
              AND status = 'dead_letter'
              AND payload_path IS NOT NULL
            ON CONFLICT (tenant_id, cleanup_id) DO UPDATE
            SET payload_path = EXCLUDED.payload_path,
                report_id = EXCLUDED.report_id,
                next_attempt_at = now(),
                updated_at = now()
            """,
            (job_id,),
        )

    @staticmethod
    def enqueue_expired_dead_letters_with_cursor(cur: Any, before: datetime) -> None:
        cur.execute(
            """
            INSERT INTO job_payload_cleanups (
                tenant_id, cleanup_id, payload_path, report_id
            )
            SELECT tenant_id, job_id, payload_path, report_id
            FROM review_jobs
            WHERE status = 'dead_letter'
              AND COALESCE(dead_lettered_at, updated_at) < %s
              AND payload_path IS NOT NULL
            ON CONFLICT (tenant_id, cleanup_id) DO UPDATE
            SET payload_path = EXCLUDED.payload_path,
                report_id = EXCLUDED.report_id,
                next_attempt_at = now(),
                updated_at = now()
            """,
            (before,),
        )
