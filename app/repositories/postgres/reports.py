"""Report persistence, optimistic revisions and report/job transactions."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from app.models import ReviewJob, ReviewReport
from app.pagination import decode_cursor, encode_cursor
from app.repositories.postgres.rows import _json, _maybe_json
from app.services.exceptions import ConflictError


class ReportMixin:
    """Report persistence, optimistic revisions and report/job transactions."""

    def _save_report(self, report: ReviewReport) -> None:
        with self._connect() as conn:
            with conn.cursor() as cur:
                self._save_report_with_cursor(cur, report)

    def _save_report_with_audit(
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

    def _complete_job_with_report(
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
                        updated_at = %s, completed_at = clock_timestamp()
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
                        job.job_id,
                        "running",
                        worker_id,
                    ),
                )
                completion = cur.fetchone()
                if completion is None:
                    return False
                job.completed_at = completion[0]
                self._save_report_with_cursor(cur, report)
                return True

    def _complete_job_with_report_and_audit(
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
                        lease_expires_at = %s, heartbeat_at = %s, updated_at = %s, completed_at = clock_timestamp()
                    WHERE job_id = %s AND status = %s AND lease_owner = %s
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
                        job.job_id,
                        "running",
                        worker_id,
                    ),
                )
                completion = cur.fetchone()
                if completion is None:
                    return False
                job.completed_at = completion[0]
                self._save_report_with_cursor(cur, report)
                for audit in audits:
                    self._append_audit_record_with_cursor(cur, audit)
                return True

    def _save_report_if_revision(
        self, report: ReviewReport, expected_revision: int
    ) -> bool:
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

    def _save_report_if_revision_with_audit(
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

    def _get_report(self, report_id: str) -> ReviewReport | None:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT payload FROM reports WHERE report_id = %s", (report_id,)
                )
                row = cur.fetchone()
        if not row:
            return None
        return ReviewReport.model_validate(_maybe_json(row[0]))

    def _list_reports(self) -> list[ReviewReport]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT payload FROM reports ORDER BY created_at DESC")
                rows = cur.fetchall()
        return [ReviewReport.model_validate(_maybe_json(row[0])) for row in rows]

    def _list_report_summaries(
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
            created_text = (
                created_at.isoformat()
                if hasattr(created_at, "isoformat")
                else str(created_at)
            )
            next_cursor = encode_cursor(created_text, str(visible[-1][0]))
        return {"items": items, "next_cursor": next_cursor, "has_more": has_more}

    def _delete_report(self, report_id: str) -> bool:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM reports WHERE report_id = %s", (report_id,))
                return bool(cur.rowcount)

    def _delete_jobs_for_report(self, report_id: str) -> int:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "DELETE FROM review_jobs WHERE report_id = %s", (report_id,)
                )
                return int(cur.rowcount)

    def _delete_report_with_jobs(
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
        deleted, _payload_paths = self._delete_report_with_jobs_and_payloads(
            report_id,
            audit_detail=audit_detail,
            actor_id=actor_id,
            credential_id=credential_id,
        )
        return deleted

    def _delete_report_with_jobs_and_payloads(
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
