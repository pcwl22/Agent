"""Async job queue: claims, leases, retries, dead letters and payload cleanup."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from app.models import ReviewJob
from app.ports.errors import JobQueueFull
from app.ports.jobs import JobQueueSnapshot
from app.repositories.postgres.rows import _job_from_row


_ADMISSION_FIELDS = (
    "job_id", "status", "filename", "payload_path", "use_span_extraction", "review_perspective",
    "report_id", "error", "attempts", "max_attempts", "next_run_at", "last_error_code", "last_error_at",
    "dead_lettered_at", "lease_owner", "lease_expires_at", "heartbeat_at", "created_at", "updated_at",
    "enqueued_at", "first_started_at", "completed_at", "cycle_attempts",
)
_ADMISSION_COLUMNS = ", ".join(_ADMISSION_FIELDS)


class JobMixin:
    """Async job queue: claims, leases, retries, dead letters and payload cleanup."""

    def _lock_job_admission(self, cur: Any) -> None:
        # Shared by new admission and manual requeue, across all API processes.
        # RLS still scopes the following reads and writes to this bound tenant.
        cur.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
                    ("review-job-admission:" + self.tenant_id,))

    def _check_job_capacity(self, cur: Any, limit: int) -> None:
        if limit > 0:
            cur.execute("SELECT count(*) FROM review_jobs WHERE status IN ('queued', 'running')")
            if cur.fetchone()[0] >= limit:
                raise JobQueueFull("tenant async queue is full")

    def _admit_job_with_audit(
        self, job: ReviewJob, audit: dict[str, Any], limit: int, *,
        key_hash: str | None = None, fingerprint: str | None = None, contract_id: str | None = None,
    ) -> tuple[ReviewJob, bool]:
        scope = "contract:" + contract_id if contract_id is not None else "global"
        with self._connect() as conn, conn.cursor() as cur:
            self._lock_job_admission(cur)
            if key_hash is not None:
                cur.execute(
                    f"SELECT request_fingerprint, {_ADMISSION_COLUMNS} FROM review_jobs "
                    "WHERE idempotency_scope = %s AND idempotency_key_hash = %s",
                    (scope, key_hash),
                )
                row = cur.fetchone()
                if row is not None:
                    if row[0] != fingerprint:
                        raise ValueError("idempotency key conflicts with another request")
                    return _job_from_row(row[1:]), False
            self._check_job_capacity(cur, limit)
            payload = job.model_dump()
            payload["status"] = job.status.value
            payload["review_perspective"] = job.review_perspective.value
            values = tuple(payload[field] for field in _ADMISSION_FIELDS) + (scope, key_hash, fingerprint)
            cur.execute(
                f"INSERT INTO review_jobs ({_ADMISSION_COLUMNS}, idempotency_scope, idempotency_key_hash, request_fingerprint) "
                f"VALUES ({', '.join(['%s'] * len(values))})", values,
            )
            if contract_id is not None:
                cur.execute("INSERT INTO contract_task_links (task_id, tenant_id, contract_id) VALUES (%s, %s, %s)",
                            (job.job_id, self.tenant_id, contract_id))
            self._append_audit_record_with_cursor(cur, audit)
        return job, True

    def _requeue_job_with_admission(
        self, job_id: str, additional_attempts: int, audit: dict[str, Any], limit: int,
    ) -> ReviewJob | None:
        with self._connect() as conn, conn.cursor() as cur:
            self._lock_job_admission(cur)
            cur.execute("SELECT status FROM review_jobs WHERE job_id = %s FOR UPDATE", (job_id,))
            row = cur.fetchone()
            if row is None or row[0] != "dead_letter":
                return None
            self._check_job_capacity(cur, limit)
            cur.execute(
                "UPDATE review_jobs SET status = 'queued', enqueued_at = clock_timestamp(), first_started_at = NULL, "
                "completed_at = NULL, cycle_attempts = 0, max_attempts = attempts + %s, next_run_at = now(), "
                "error = NULL, dead_lettered_at = NULL, lease_owner = NULL, lease_expires_at = NULL, updated_at = now() "
                f"WHERE job_id = %s AND status = 'dead_letter' RETURNING {_ADMISSION_COLUMNS}",
                (max(1, additional_attempts), job_id),
            )
            row = cur.fetchone()
            if row is None:
                return None
            self._append_audit_record_with_cursor(cur, audit)
            return _job_from_row(row)

    def _save_job(self, job: ReviewJob) -> None:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO review_jobs (
                        job_id, status, filename, payload_path, use_span_extraction,
                        review_perspective, report_id, error, attempts, max_attempts,
                        next_run_at, last_error_code, last_error_at, dead_lettered_at, lease_owner,
                        lease_expires_at, heartbeat_at, created_at, updated_at,
                              enqueued_at, first_started_at, completed_at, cycle_attempts
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                            %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s
                    )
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
                        updated_at = EXCLUDED.updated_at,
                        enqueued_at = EXCLUDED.enqueued_at,
                        first_started_at = EXCLUDED.first_started_at,
                        completed_at = EXCLUDED.completed_at,
                        cycle_attempts = EXCLUDED.cycle_attempts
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
                        job.enqueued_at,
                        job.first_started_at,
                        job.completed_at,
                        job.cycle_attempts,
                    ),
                )

    def _get_job(self, job_id: str) -> ReviewJob | None:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT job_id, status, filename, payload_path, use_span_extraction,
                           review_perspective, report_id, error, attempts, max_attempts,
                           next_run_at, last_error_code, last_error_at, dead_lettered_at, lease_owner,
                           lease_expires_at, heartbeat_at, created_at, updated_at,
                              enqueued_at, first_started_at, completed_at, cycle_attempts
                    FROM review_jobs WHERE job_id = %s
                    """,
                    (job_id,),
                )
                row = cur.fetchone()
        if not row:
            return None
        return _job_from_row(row)

    def _delete_dead_letter_job(self, job_id: str) -> bool:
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

    def _delete_dead_letter_job_with_audit(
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

    def _purge_expired_dead_letter_jobs(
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

    def _purge_expired_dead_letter_jobs_with_audit(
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

    def _list_jobs(self, status: str | None = None) -> list[ReviewJob]:
        sql = """
            SELECT job_id, status, filename, payload_path, use_span_extraction,
                   review_perspective, report_id, error, attempts, max_attempts,
                   next_run_at, last_error_code, last_error_at, dead_lettered_at, lease_owner,
                   lease_expires_at, heartbeat_at, created_at, updated_at,
                              enqueued_at, first_started_at, completed_at, cycle_attempts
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

    def _count_jobs_by_status(self) -> dict[str, int]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT status, COUNT(*) FROM review_jobs GROUP BY status")
                rows = cur.fetchall()
        return {str(status): int(count) for status, count in rows}

    def _get_job_queue_snapshot(self) -> JobQueueSnapshot:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute("""
                    WITH visible AS (
                        SELECT *,
                            (attempts < max_attempts AND (
                                (status = 'queued' AND (next_run_at IS NULL OR next_run_at <= now()))
                                OR (status = 'running' AND (lease_expires_at IS NULL OR lease_expires_at <= now()))
                            )) AS eligible,
                            CASE WHEN status = 'queued' THEN COALESCE(next_run_at, enqueued_at, created_at)
                                 ELSE COALESCE(lease_expires_at, updated_at) END AS eligible_since
                        FROM review_jobs
                    )
                    SELECT COUNT(*) FILTER (WHERE status = 'queued'),
                           COUNT(*) FILTER (WHERE status = 'running'),
                           COUNT(*) FILTER (WHERE status = 'dead_letter'),
                           COUNT(*) FILTER (WHERE eligible),
                           COUNT(*) FILTER (WHERE status = 'queued' AND attempts < max_attempts AND next_run_at > now()),
                           COUNT(*) FILTER (WHERE status = 'running' AND lease_expires_at > now()),
                           COUNT(*) FILTER (WHERE status = 'running' AND (lease_expires_at IS NULL OR lease_expires_at <= now())),
                           COALESCE(MAX(GREATEST(0, EXTRACT(EPOCH FROM (now() - eligible_since)))) FILTER (WHERE eligible), 0),
                           EXTRACT(EPOCH FROM now())
                    FROM visible
                """)
                row = cur.fetchone()
        return {
            "queued": int(row[0]), "running": int(row[1]), "dead_letter": int(row[2]),
            "ready": int(row[3]), "deferred": int(row[4]), "active_running": int(row[5]),
            "expired_running": int(row[6]), "oldest_ready_age_seconds": float(row[7]),
            "observed_at": float(row[8]),
        }

    def _list_terminal_job_payloads(self, limit: int = 100) -> list[tuple[str, str]]:
        """Return terminal job payload paths visible to the current tenant."""
        return self._payload_cleanup_repository.list_terminal_job_payloads(limit)

    def _mark_terminal_job_payload_cleaned(self, job_id: str, payload_path: str) -> bool:
        """Clear a terminal job's payload reference after unlink or confirmed absence."""
        return self._payload_cleanup_repository.mark_terminal_job_payload_cleaned(
            job_id, payload_path
        )

    def _list_job_payload_cleanups(self, limit: int = 100) -> list[tuple[str, str]]:
        """Return durable payload cleanup work that is due for this tenant."""
        return self._payload_cleanup_repository.list_cleanups(limit)

    def _complete_job_payload_cleanup(self, cleanup_id: str) -> bool:
        return self._payload_cleanup_repository.complete_cleanup(cleanup_id)

    def _complete_job_payload_cleanup_by_path(self, payload_path: str) -> int:
        return self._payload_cleanup_repository.complete_cleanup_by_path(payload_path)

    def _fail_job_payload_cleanup(self, cleanup_id: str, error: str) -> bool:
        """Record a bounded diagnostic and exponentially defer the next retry."""
        return self._payload_cleanup_repository.fail_cleanup(cleanup_id, error)

    def _claim_job(
        self, job_id: str, worker_id: str, lease_seconds: int = 300
    ) -> ReviewJob | None:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE review_jobs
                    SET status = %s,
                        attempts = attempts + 1,
                        enqueued_at = CASE WHEN cycle_attempts IS NOT NULL OR attempts = 0
                            THEN COALESCE(enqueued_at, created_at) ELSE enqueued_at END,
                        first_started_at = CASE WHEN cycle_attempts IS NOT NULL OR attempts = 0
                            THEN COALESCE(first_started_at, clock_timestamp()) ELSE first_started_at END,
                        cycle_attempts = COALESCE(cycle_attempts, CASE WHEN attempts = 0 THEN 0 END) + 1,
                        completed_at = NULL,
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
                              lease_expires_at, heartbeat_at, created_at, updated_at,
                              enqueued_at, first_started_at, completed_at, cycle_attempts
                    """,
                    (
                        "running",
                        worker_id,
                        max(1, lease_seconds),
                        job_id,
                        "queued",
                        "running",
                    ),
                )
                row = cur.fetchone()
        return _job_from_row(row) if row else None

    def _claim_jobs(
        self, limit: int, worker_id: str, lease_seconds: int = 300
    ) -> list[ReviewJob]:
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
                        enqueued_at = CASE WHEN jobs.cycle_attempts IS NOT NULL OR jobs.attempts = 0
                            THEN COALESCE(jobs.enqueued_at, jobs.created_at) ELSE jobs.enqueued_at END,
                        first_started_at = CASE WHEN jobs.cycle_attempts IS NOT NULL OR jobs.attempts = 0
                            THEN COALESCE(jobs.first_started_at, clock_timestamp()) ELSE jobs.first_started_at END,
                        cycle_attempts = COALESCE(jobs.cycle_attempts, CASE WHEN jobs.attempts = 0 THEN 0 END) + 1,
                        completed_at = NULL,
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
                              jobs.heartbeat_at, jobs.created_at, jobs.updated_at,
                              jobs.enqueued_at, jobs.first_started_at, jobs.completed_at, jobs.cycle_attempts
                    """,
                    (
                        "queued",
                        "running",
                        max(0, limit),
                        "running",
                        worker_id,
                        max(1, lease_seconds),
                    ),
                )
                rows = cur.fetchall()
        return sorted(
            (_job_from_row(row) for row in rows), key=lambda item: item.created_at
        )

    def _sweep_exhausted_jobs(self) -> int:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE review_jobs
                    SET status = 'dead_letter',
                        completed_at = clock_timestamp(),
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

    def _create_job_with_audit(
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
                        lease_owner, lease_expires_at, heartbeat_at, created_at, updated_at,
                              enqueued_at, first_started_at, completed_at, cycle_attempts
                    ) VALUES (
                        %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                        %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s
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
                        job.enqueued_at,
                        job.first_started_at,
                        job.completed_at,
                        job.cycle_attempts,
                    ),
                )
                self._append_audit_record_with_cursor(cur, audit)

    def _create_job_idempotently(
        self,
        job: ReviewJob,
        key_hash: str,
        fingerprint: str,
        scope: str = "global",
    ) -> tuple[ReviewJob, bool]:
        return self._insert_job_idempotently(
            job,
            key_hash,
            fingerprint,
            scope=scope,
            audit=None,
        )

    def _create_job_idempotently_with_audit(
        self,
        job: ReviewJob,
        key_hash: str,
        fingerprint: str,
        audit: dict[str, Any],
        scope: str = "global",
    ) -> tuple[ReviewJob, bool]:
        return self._insert_job_idempotently(
            job,
            key_hash,
            fingerprint,
            scope=scope,
            audit=audit,
        )

    def _insert_job_idempotently(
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
                              enqueued_at, first_started_at, completed_at, cycle_attempts,
                        idempotency_scope, idempotency_key_hash, request_fingerprint
                    ) VALUES (
                        %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                        %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s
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
                        job.enqueued_at,
                        job.first_started_at,
                        job.completed_at,
                        job.cycle_attempts,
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
                           lease_owner, lease_expires_at, heartbeat_at, created_at, updated_at,
                              enqueued_at, first_started_at, completed_at, cycle_attempts
                    FROM review_jobs
                    WHERE idempotency_scope = %s AND idempotency_key_hash = %s
                    """,
                    (scope, key_hash),
                )
                row = cur.fetchone()
                if row is None:
                    raise RuntimeError(
                        "idempotent job insert conflicted without an existing row"
                    )
                if row[0] != fingerprint:
                    raise ValueError("idempotency key conflicts with another request")
                return _job_from_row(row[1:]), False

    def _requeue_job(
        self, job_id: str, additional_attempts: int = 3
    ) -> ReviewJob | None:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE review_jobs
                    SET status = 'queued',
                        enqueued_at = clock_timestamp(), first_started_at = NULL,
                        completed_at = NULL, cycle_attempts = 0,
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
                              lease_owner, lease_expires_at, heartbeat_at, created_at, updated_at,
                              enqueued_at, first_started_at, completed_at, cycle_attempts
                    """,
                    (max(1, additional_attempts), job_id),
                )
                row = cur.fetchone()
        return _job_from_row(row) if row else None

    def _requeue_job_with_audit(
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
                        enqueued_at = clock_timestamp(), first_started_at = NULL,
                        completed_at = NULL, cycle_attempts = 0,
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
                              lease_owner, lease_expires_at, heartbeat_at, created_at, updated_at,
                              enqueued_at, first_started_at, completed_at, cycle_attempts
                    """,
                    (max(1, additional_attempts), job_id),
                )
                row = cur.fetchone()
                if row is None:
                    return None
                self._append_audit_record_with_cursor(cur, audit)
                return _job_from_row(row)

    def _heartbeat_job(
        self, job_id: str, worker_id: str, lease_seconds: int = 300
    ) -> bool:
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

    def _update_job_if_owner(self, job: ReviewJob, worker_id: str) -> bool:
        """Persist a worker result only if the current running lease is still owned."""
        with self._connect() as conn:
            with conn.cursor() as cur:
                return self._update_job_if_owner_with_cursor(cur, job, worker_id)

    def _update_job_if_owner_with_audit(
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
    def _update_job_if_owner_with_cursor(
        cur: Any, job: ReviewJob, worker_id: str
    ) -> bool:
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
                updated_at = %s,
                completed_at = CASE WHEN %s IN ('succeeded', 'failed', 'dead_letter')
                    THEN clock_timestamp() ELSE NULL END
            WHERE job_id = %s
              AND status = %s
              AND lease_owner = %s
              AND lease_expires_at > now()
            RETURNING completed_at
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
                job.status.value,
                job.job_id,
                "running",
                worker_id,
            ),
        )
        row = cur.fetchone()
        if row is None:
            return False
        job.completed_at = row[0]
        return True
