"""InMemoryStore adapter implementation."""

from __future__ import annotations
import builtins
import threading
from datetime import datetime, timedelta, timezone
from typing import Any
from app.contract_records import (
    AgentExecutionRecord,
    ContractRecord,
    contract_list_item,
)
from app.logger import get_logger
from app.models import AuditLogEntry, JobStatus, ReviewJob, ReviewReport
from app.ports.jobs import JobQueueSnapshot
from app.pagination import paginate_items
from app.ports.views import attach_aggregate_views
from app.services.exceptions import ConflictError
from app.repositories.local.common import (
    _report_summary_row,
    _job_is_claimable,
    _job_lease_is_active,
    _mark_job_claimed,
    _mark_job_dead_letter,
    _mark_job_requeued,
    _preserve_job_timing,
    _queue_snapshot,
    _PayloadCleanup,
)
from app.repositories.local.job_admission import LocalJobAdmission

logger = get_logger(__name__)


class InMemoryStore(LocalJobAdmission):
    """全内存 store,实现与 PostgresStore 相同的接口(reports + jobs + audit)。

    用途:
      - 测试注入:让 API 测试无需真实 Postgres 即可覆盖报告/任务/审计全链路。
      - 无 DB 的临时运行。
    读写取深拷贝,模拟 Postgres 序列化边界,避免调用方误改内部状态;加锁支持后台任务并发。
    """

    def __init__(self) -> None:
        self._reports: dict[str, ReviewReport] = {}
        self._contracts: dict[str, ContractRecord] = {}
        self._contract_tasks: dict[str, str] = {}
        self._agent_executions: dict[str, AgentExecutionRecord] = {}
        self._jobs: dict[str, ReviewJob] = {}
        self._payload_cleanups: dict[str, _PayloadCleanup] = {}
        self._audit: builtins.list[AuditLogEntry] = []
        self._audit_seq = 0
        self._job_idempotency: dict[str, tuple[str, str]] = {}
        self._lock = threading.RLock()
        attach_aggregate_views(self)

    def _create_contract(self, contract: ContractRecord) -> None:
        if contract.tenant_id != "default":
            raise ValueError("local store is single tenant")
        with self._lock:
            if contract.contract_id in self._contracts:
                raise ConflictError("合同 ID 已存在")
            self._contracts[contract.contract_id] = contract.model_copy(deep=True)

    def _get_contract(self, contract_id: str) -> ContractRecord | None:
        with self._lock:
            record = self._contracts.get(contract_id)
            return record.model_copy(deep=True) if record else None

    def _link_contract_task(self, contract_id: str, task_id: str) -> None:
        with self._lock:
            if contract_id not in self._contracts:
                raise ValueError("contract not found")
            if task_id not in self._jobs:
                raise ValueError("job not found")
            self._contract_tasks[task_id] = contract_id

    def _get_contract_for_task(self, task_id: str) -> str | None:
        with self._lock:
            return self._contract_tasks.get(task_id)

    def _get_latest_contract_task(self, contract_id: str) -> ReviewJob | None:
        with self._lock:
            jobs = [
                self._jobs[task_id]
                for task_id, linked in self._contract_tasks.items()
                if linked == contract_id and task_id in self._jobs
            ]
            job = max(
                jobs, key=lambda item: (item.created_at, item.job_id), default=None
            )
            return job.model_copy(deep=True) if job else None

    def _list_contracts(self, *, limit: int = 100, cursor: str | None = None) -> dict:
        with self._lock:
            records = [
                contract_list_item(
                    record, self._get_latest_contract_task(record.contract_id)
                )
                for record in self._contracts.values()
            ]
        return paginate_items(
            records, limit=limit, cursor=cursor, id_key="contract_id", descending=True
        )

    def _save_agent_execution(self, record: AgentExecutionRecord) -> None:
        if record.tenant_id != "default":
            raise ValueError("local store is single tenant")
        with self._lock:
            if record.execution_id in self._agent_executions:
                raise ConflictError("Agent 执行 ID 已存在")
            self._agent_executions[record.execution_id] = record.model_copy(deep=True)

    def _list_agent_executions(
        self, task_id: str
    ) -> builtins.list[AgentExecutionRecord]:
        with self._lock:
            records = [
                record.model_copy(deep=True)
                for record in self._agent_executions.values()
                if record.task_id == task_id
            ]
        return sorted(
            records, key=lambda record: (record.created_at, record.execution_id)
        )

    # -- reports -- #
    def _save_report(self, report: ReviewReport) -> None:
        with self._lock:
            if report.report_id in self._reports:
                raise ConflictError("报告 ID 已存在，拒绝覆盖已有报告")
            self._reports[report.report_id] = report.model_copy(deep=True)

    def _save_report_if_revision(
        self, report: ReviewReport, expected_revision: int
    ) -> bool:
        with self._lock:
            current = self._reports.get(report.report_id)
            if current is None or current.revision != expected_revision:
                return False
            self._reports[report.report_id] = report.model_copy(deep=True)
            return True

    def _get_report(self, report_id: str) -> ReviewReport | None:
        with self._lock:
            report = self._reports.get(report_id)
            return report.model_copy(deep=True) if report else None

    def _list_reports(self) -> builtins.list[ReviewReport]:
        with self._lock:
            reports = [r.model_copy(deep=True) for r in self._reports.values()]
        return sorted(reports, key=lambda r: r.created_at, reverse=True)

    def _list_report_summaries(
        self, limit: int = 100, cursor: str | None = None
    ) -> dict[str, Any]:
        """Keyset-paginated archive projection, same shape as the PostgreSQL store."""
        rows = [_report_summary_row(report) for report in self._list_reports()]
        return paginate_items(
            rows,
            limit=limit,
            cursor=cursor,
            id_key="report_id",
            descending=True,
        )

    def _delete_report(self, report_id: str) -> bool:
        with self._lock:
            return self._reports.pop(report_id, None) is not None

    # -- async jobs -- #
    def _save_job(self, job: ReviewJob) -> None:
        with self._lock:
            self._jobs[job.job_id] = job.model_copy(deep=True)

    def _delete_dead_letter_job(self, job_id: str) -> bool:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None or job.status != JobStatus.DEAD_LETTER:
                return False
            if job.payload_path:
                self._payload_cleanups[job_id] = {
                    "cleanup_id": job_id,
                    "payload_path": job.payload_path,
                    "report_id": job.report_id,
                    "attempts": 0,
                    "next_attempt_at": datetime.now(timezone.utc),
                }
            del self._jobs[job_id]
            return True

    def _purge_expired_dead_letter_jobs(
        self, before: datetime
    ) -> builtins.list[tuple[str, str | None]]:
        with self._lock:
            expired = [
                job.model_copy(deep=True)
                for job in self._jobs.values()
                if job.status == JobStatus.DEAD_LETTER
                and (job.dead_lettered_at or job.updated_at) < before
            ]
            for job in expired:
                if job.payload_path:
                    self._payload_cleanups[job.job_id] = {
                        "cleanup_id": job.job_id,
                        "payload_path": job.payload_path,
                        "report_id": job.report_id,
                        "attempts": 0,
                        "next_attempt_at": datetime.now(timezone.utc),
                    }
                self._jobs.pop(job.job_id, None)
            return [(job.job_id, job.payload_path) for job in expired]

    def _claim_job(
        self, job_id: str, worker_id: str, lease_seconds: int = 300
    ) -> ReviewJob | None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None or not _job_is_claimable(job):
                return None
            claimed = job.model_copy(deep=True)
            _mark_job_claimed(claimed, worker_id, lease_seconds)
            self._jobs[job_id] = claimed.model_copy(deep=True)
            return claimed

    def _claim_jobs(
        self, limit: int, worker_id: str, lease_seconds: int = 300
    ) -> builtins.list[ReviewJob]:
        with self._lock:
            claimed: builtins.list[ReviewJob] = []
            jobs = sorted(self._jobs.values(), key=lambda item: item.created_at)
            for job in jobs:
                if len(claimed) >= max(0, limit):
                    break
                if not _job_is_claimable(job):
                    continue
                item = job.model_copy(deep=True)
                _mark_job_claimed(item, worker_id, lease_seconds)
                self._jobs[item.job_id] = item.model_copy(deep=True)
                claimed.append(item)
            return claimed

    def _sweep_exhausted_jobs(self) -> int:
        with self._lock:
            changed = 0
            now = datetime.now(timezone.utc)
            for job_id, stored in list(self._jobs.items()):
                if (
                    stored.status == JobStatus.RUNNING
                    and stored.attempts >= stored.max_attempts
                    and (
                        stored.lease_expires_at is None
                        or stored.lease_expires_at <= now
                    )
                ):
                    item = stored.model_copy(deep=True)
                    _mark_job_dead_letter(item, now)
                    self._jobs[job_id] = item
                    self._add_audit(
                        "job.dead_letter",
                        "review_job",
                        item.job_id,
                        {"reason": "retry_exhausted", "attempts": item.attempts},
                    )
                    changed += 1
            return changed

    def _create_job_idempotently(
        self,
        job: ReviewJob,
        key_hash: str,
        fingerprint: str,
    ) -> tuple[ReviewJob, bool]:
        with self._lock:
            existing = self._job_idempotency.get(key_hash)
            if existing:
                existing_fingerprint, job_id = existing
                if existing_fingerprint != fingerprint:
                    raise ValueError("idempotency key conflicts with another request")
                stored = self._jobs.get(job_id)
                if stored is not None:
                    return stored.model_copy(deep=True), False
            self._jobs[job.job_id] = job.model_copy(deep=True)
            self._job_idempotency[key_hash] = (fingerprint, job.job_id)
            return job.model_copy(deep=True), True

    def _requeue_job(
        self, job_id: str, additional_attempts: int = 3
    ) -> ReviewJob | None:
        with self._lock:
            stored = self._jobs.get(job_id)
            if stored is None or stored.status != JobStatus.DEAD_LETTER:
                return None
            job = stored.model_copy(deep=True)
            _mark_job_requeued(job, additional_attempts)
            self._jobs[job_id] = job.model_copy(deep=True)
            return job

    def _heartbeat_job(
        self, job_id: str, worker_id: str, lease_seconds: int = 300
    ) -> bool:
        """Renew a running job lease only while ``worker_id`` still owns it."""
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None or not _job_lease_is_active(job, worker_id):
                return False
            renewed = job.model_copy(deep=True)
            now = datetime.now(timezone.utc)
            renewed.heartbeat_at = now
            renewed.lease_expires_at = now + timedelta(seconds=max(1, lease_seconds))
            renewed.updated_at = now
            self._jobs[job_id] = renewed
            return True

    def _update_job_if_owner(self, job: ReviewJob, worker_id: str) -> bool:
        """Persist a worker result only if the current running lease is still owned."""
        with self._lock:
            current = self._jobs.get(job.job_id)
            if current is None or not _job_lease_is_active(current, worker_id):
                return False
            _preserve_job_timing(job, current)
            self._jobs[job.job_id] = job.model_copy(deep=True)
            return True

    def _get_job(self, job_id: str) -> ReviewJob | None:
        with self._lock:
            job = self._jobs.get(job_id)
            return job.model_copy(deep=True) if job else None

    def _list_jobs(self, status: str | None = None) -> builtins.list[ReviewJob]:
        with self._lock:
            jobs = [job.model_copy(deep=True) for job in self._jobs.values()]
        if status is not None:
            jobs = [job for job in jobs if job.status.value == status]
        return sorted(jobs, key=lambda item: item.created_at)

    def _get_job_queue_snapshot(self) -> JobQueueSnapshot:
        with self._lock:
            return _queue_snapshot(list(self._jobs.values()))

    def _count_jobs_by_status(self) -> dict[str, int]:
        with self._lock:
            counts: dict[str, int] = {}
            for job in self._jobs.values():
                counts[job.status.value] = counts.get(job.status.value, 0) + 1
            return counts

    def _list_terminal_job_payloads(
        self, limit: int = 100
    ) -> builtins.list[tuple[str, str]]:
        with self._lock:
            return [
                (job.job_id, job.payload_path)
                for job in self._jobs.values()
                if job.status in {JobStatus.SUCCEEDED, JobStatus.FAILED}
                and job.payload_path
            ][: max(0, int(limit))]

    def _mark_terminal_job_payload_cleaned(
        self, job_id: str, payload_path: str
    ) -> bool:
        with self._lock:
            job = self._jobs.get(job_id)
            if (
                job is None
                or job.status not in {JobStatus.SUCCEEDED, JobStatus.FAILED}
                or job.payload_path != payload_path
            ):
                return False
            job.payload_path = None
            return True

    def enqueue_job_payload_cleanup(
        self,
        cleanup_id: str,
        payload_path: str,
        report_id: str | None = None,
    ) -> None:
        with self._lock:
            self._payload_cleanups[cleanup_id] = {
                "cleanup_id": cleanup_id,
                "payload_path": payload_path,
                "report_id": report_id,
                "attempts": 0,
                "next_attempt_at": datetime.now(timezone.utc),
            }

    def _list_job_payload_cleanups(
        self, limit: int = 100
    ) -> builtins.list[tuple[str, str]]:
        now = datetime.now(timezone.utc)
        with self._lock:
            records = [
                item
                for item in self._payload_cleanups.values()
                if item["next_attempt_at"] <= now
            ]
            records.sort(key=lambda item: item["next_attempt_at"])
            return [
                (str(item["cleanup_id"]), str(item["payload_path"]))
                for item in records[: max(0, int(limit))]
            ]

    def _complete_job_payload_cleanup(self, cleanup_id: str) -> bool:
        with self._lock:
            return self._payload_cleanups.pop(cleanup_id, None) is not None

    def _complete_job_payload_cleanup_by_path(self, payload_path: str) -> int:
        with self._lock:
            ids = [
                cleanup_id
                for cleanup_id, item in self._payload_cleanups.items()
                if item["payload_path"] == payload_path
            ]
            for cleanup_id in ids:
                self._payload_cleanups.pop(cleanup_id, None)
            return len(ids)

    def _fail_job_payload_cleanup(self, cleanup_id: str, error: str) -> bool:
        with self._lock:
            item = self._payload_cleanups.get(cleanup_id)
            if item is None:
                return False
            attempts = int(item["attempts"]) + 1
            item["attempts"] = attempts
            item["last_error"] = str(error)[:500]
            item["next_attempt_at"] = datetime.now(timezone.utc) + timedelta(
                seconds=min(3600, 5 * (2 ** min(attempts - 1, 9)))
            )
            return True

    def _delete_jobs_for_report(self, report_id: str) -> int:
        with self._lock:
            ids = [jid for jid, job in self._jobs.items() if job.report_id == report_id]
            for jid in ids:
                job = self._jobs[jid]
                if job.payload_path:
                    self._payload_cleanups[jid] = {
                        "cleanup_id": jid,
                        "payload_path": job.payload_path,
                        "report_id": report_id,
                        "attempts": 0,
                        "next_attempt_at": datetime.now(timezone.utc),
                    }
                self._jobs.pop(jid, None)
            return len(ids)

    # -- audit -- #
    def _add_audit(
        self,
        action: str,
        resource_type: str,
        resource_id: str,
        detail: dict | None = None,
    ) -> AuditLogEntry:
        with self._lock:
            self._audit_seq += 1
            entry = AuditLogEntry(
                id=self._audit_seq,
                action=action,
                resource_type=resource_type,
                resource_id=resource_id,
                detail=detail or {},
                request_id=(detail or {}).get("request_id"),
                request_method=(detail or {}).get("request_method"),
                request_path=(detail or {}).get("request_path"),
                created_at=datetime.now(timezone.utc),
            )
            self._audit.append(entry)
            return entry.model_copy(deep=True)

    def _list_audit_logs(self, limit: int = 50) -> builtins.list[AuditLogEntry]:
        limit = max(1, min(int(limit), 500))
        with self._lock:
            return [e.model_copy(deep=True) for e in reversed(self._audit)][:limit]
