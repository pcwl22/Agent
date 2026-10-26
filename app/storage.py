"""Persistent report storage.

MVP used an in-memory dict, which loses reports on restart. This JSON-backed
store is intentionally small and boring: one report per file, atomic replace on
write, and Pydantic validation on load.
"""
from __future__ import annotations

import json
import builtins
import re
import tempfile
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, TypedDict, NotRequired

from app.contract_records import AgentExecutionRecord, ContractRecord, contract_list_item
from app.logger import get_logger
from app.models import AuditLogEntry, JobStatus, ReviewJob, ReviewReport
from app.pagination import paginate_items
from app.ports.views import attach_aggregate_views
from app.services.exceptions import ConflictError

logger = get_logger(__name__)


def _report_summary_row(report: ReviewReport) -> dict[str, Any]:
    """Archive-list projection, mirroring the PostgreSQL ``summary`` column."""
    created_at = report.created_at
    summary = report.summary
    return {
        "report_id": report.report_id,
        "contract_name": report.contract_name,
        "contract_type": report.contract_type,
        "created_at": (
            created_at.isoformat() if hasattr(created_at, "isoformat") else str(created_at)
        ),
        "summary": (
            summary.model_dump() if hasattr(summary, "model_dump") else dict(summary or {})
        ),
    }


class _PayloadCleanup(TypedDict):
    cleanup_id: str
    payload_path: str
    report_id: str | None
    attempts: int
    next_attempt_at: datetime
    last_error: NotRequired[str]


class JsonReportStore:
    """File-backed report store for production-friendly persistence."""

    def __init__(self, root: str | Path) -> None:
        self.root = Path(root)
        self._audit_lock = threading.RLock()
        self._job_lock = threading.RLock()
        self._report_lock = threading.RLock()
        attach_aggregate_views(self)

    def _record_path(self, kind: str, identifier: str) -> Path:
        safe = re.sub(r"[^A-Za-z0-9_.-]", "_", identifier).strip("._")
        if not safe:
            raise ValueError("record identifier is empty")
        return self.root / kind / f"{safe}.json"

    def _write_record(self, path: Path, payload: str) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            "w", encoding="utf-8", dir=path.parent, delete=False,
            prefix=f".{path.stem}.", suffix=".tmp",
        ) as tmp:
            tmp.write(payload)
            tmp_path = Path(tmp.name)
        tmp_path.replace(path)

    def _create_contract(self, contract: ContractRecord) -> None:
        if contract.tenant_id != "default":
            raise ValueError("local store is single tenant")
        with self._report_lock:
            path = self._record_path("contracts", contract.contract_id)
            if path.exists():
                raise ConflictError("合同 ID 已存在")
            self._write_record(path, contract.model_dump_json())

    def _get_contract(self, contract_id: str) -> ContractRecord | None:
        path = self._record_path("contracts", contract_id)
        return ContractRecord.model_validate_json(path.read_text(encoding="utf-8")) if path.exists() else None

    def _link_contract_task(self, contract_id: str, task_id: str) -> None:
        if self._get_contract(contract_id) is None:
            raise ValueError("contract not found")
        if self._get_job(task_id) is None:
            raise ValueError("job not found")
        self._write_record(
            self._record_path("contract_task_links", task_id),
            json.dumps({"contract_id": contract_id}),
        )

    def _get_contract_for_task(self, task_id: str) -> str | None:
        path = self._record_path("contract_task_links", task_id)
        return json.loads(path.read_text(encoding="utf-8"))["contract_id"] if path.exists() else None

    def _get_latest_contract_task(self, contract_id: str) -> ReviewJob | None:
        jobs = [self._get_job(path.stem) for path in (self.root / "contract_task_links").glob("*.json")
                if json.loads(path.read_text(encoding="utf-8")).get("contract_id") == contract_id]
        present = [job for job in jobs if job is not None]
        if not present:
            return None
        return max(present, key=lambda job: (job.created_at, job.job_id))

    def _list_contracts(self, *, limit: int = 100, cursor: str | None = None) -> dict:
        with self._report_lock:
            root = self.root / "contracts"
            records = [
                ContractRecord.model_validate_json(path.read_text(encoding="utf-8"))
                for path in root.glob("*.json")
            ] if root.exists() else []
        return paginate_items(
            (contract_list_item(record, self._get_latest_contract_task(record.contract_id)) for record in records),
            limit=limit, cursor=cursor, id_key="contract_id", descending=True,
        )

    def _save_agent_execution(self, record: AgentExecutionRecord) -> None:
        if record.tenant_id != "default":
            raise ValueError("local store is single tenant")
        with self._report_lock:
            path = self._record_path("agent_executions", record.execution_id)
            if path.exists():
                raise ConflictError("Agent 执行 ID 已存在")
            self._write_record(path, record.model_dump_json())

    def _list_agent_executions(self, task_id: str) -> builtins.list[AgentExecutionRecord]:
        root = self.root / "agent_executions"
        records = [
            AgentExecutionRecord.model_validate_json(path.read_text(encoding="utf-8"))
            for path in root.glob("*.json")
        ] if root.exists() else []
        return sorted((record for record in records if record.task_id == task_id),
                      key=lambda record: (record.created_at, record.execution_id))

    def save(self, report: ReviewReport) -> None:
        with self._report_lock:
            target = self._path(report.report_id)
            if target.exists():
                raise ConflictError("报告 ID 已存在，拒绝覆盖已有报告")
            self._write_report(report, target)

    def get(self, report_id: str) -> ReviewReport | None:
        path = self._path(report_id)
        if not path.exists():
            return None
        try:
            return ReviewReport.model_validate_json(path.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            logger.exception("报告读取失败: %s", path)
            return None

    def list(self) -> builtins.list[ReviewReport]:
        with self._report_lock:
            if not self.root.exists():
                return []
            reports: builtins.list[ReviewReport] = []
            for path in sorted(self.root.glob("*.json")):
                try:
                    reports.append(
                        ReviewReport.model_validate_json(path.read_text(encoding="utf-8"))
                    )
                except Exception:  # noqa: BLE001
                    logger.exception("跳过损坏报告文件: %s", path)
        return sorted(reports, key=lambda r: r.created_at, reverse=True)

    def delete(self, report_id: str) -> bool:
        with self._report_lock:
            path = self._path(report_id)
            if not path.exists():
                return False
            path.unlink()
            logger.info("报告已删除: %s", path)
            return True

    def _path(self, report_id: str) -> Path:
        safe = re.sub(r"[^A-Za-z0-9_.-]", "_", report_id).strip("._")
        if not safe:
            safe = "report"
        return self.root / f"{safe}.json"

    # -- 统一接口别名(与 PostgresStore/InMemoryStore 同名,便于 api 层不做鸭子判断) -- #
    def _save_report(self, report: ReviewReport) -> None:
        self.save(report)

    def _save_report_if_revision(self, report: ReviewReport, expected_revision: int) -> bool:
        with self._report_lock:
            current = self.get(report.report_id)
            if current is None or current.revision != expected_revision:
                return False
            self._write_report(report, self._path(report.report_id))
            return True

    def _write_report(self, report: ReviewReport, target: Path) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        payload = report.model_dump_json(indent=2)
        with tempfile.NamedTemporaryFile(
            "w",
            encoding="utf-8",
            dir=self.root,
            delete=False,
            prefix=f".{target.stem}.",
            suffix=".tmp",
        ) as tmp:
            tmp.write(payload)
            tmp_path = Path(tmp.name)
        tmp_path.replace(target)
        logger.info("报告已持久化: %s", target)

    def _get_report(self, report_id: str) -> ReviewReport | None:
        return self.get(report_id)

    def _list_reports(self) -> builtins.list[ReviewReport]:
        return self.list()

    def _list_report_summaries(
        self, limit: int = 100, cursor: str | None = None
    ) -> dict[str, Any]:
        """Keyset-paginated archive projection, same shape as the PostgreSQL store."""
        rows = [_report_summary_row(report) for report in self.list()]
        return paginate_items(
            rows,
            limit=limit,
            cursor=cursor,
            id_key="report_id",
            descending=True,
        )

    def _delete_report(self, report_id: str) -> bool:
        return self.delete(report_id)

    # -- async jobs(文件持久化,重启后仍可查状态) -- #
    def _jobs_dir(self) -> Path:
        return self.root / "jobs"

    def _payload_cleanup_dir(self) -> Path:
        return self.root / "job_payload_cleanups"

    def _payload_cleanup_path(self, cleanup_id: str) -> Path:
        safe = re.sub(r"[^A-Za-z0-9_.-]", "_", cleanup_id).strip("._") or "cleanup"
        return self._payload_cleanup_dir() / f"{safe}.json"

    def _job_path(self, job_id: str) -> Path:
        safe = re.sub(r"[^A-Za-z0-9_.-]", "_", job_id).strip("._") or "job"
        return self._jobs_dir() / f"{safe}.json"

    def _save_job(self, job: ReviewJob) -> None:
        with self._job_lock:
            self._jobs_dir().mkdir(parents=True, exist_ok=True)
            target = self._job_path(job.job_id)
            with tempfile.NamedTemporaryFile(
                "w", encoding="utf-8", dir=self._jobs_dir(), delete=False,
                prefix=f".{target.stem}.", suffix=".tmp",
            ) as tmp:
                tmp.write(job.model_dump_json(indent=2))
                tmp_path = Path(tmp.name)
            tmp_path.replace(target)

    def _get_job(self, job_id: str) -> ReviewJob | None:
        with self._job_lock:
            path = self._job_path(job_id)
            if not path.exists():
                return None
            try:
                return ReviewJob.model_validate_json(path.read_text(encoding="utf-8"))
            except Exception:  # noqa: BLE001
                logger.exception("任务读取失败: %s", path)
                return None

    def _delete_dead_letter_job(self, job_id: str) -> bool:
        with self._job_lock:
            job = self._get_job(job_id)
            if job is None or job.status != JobStatus.DEAD_LETTER:
                return False
            if job.payload_path:
                self.enqueue_job_payload_cleanup(job_id, job.payload_path, job.report_id)
            self._job_path(job_id).unlink(missing_ok=True)
            return True

    def _purge_expired_dead_letter_jobs(self, before: datetime) -> builtins.list[tuple[str, str | None]]:
        with self._job_lock:
            expired = [
                job
                for job in self._list_jobs(status=JobStatus.DEAD_LETTER.value)
                if (job.dead_lettered_at or job.updated_at) < before
            ]
            for job in expired:
                if job.payload_path:
                    self.enqueue_job_payload_cleanup(
                        job.job_id, job.payload_path, job.report_id
                    )
                self._job_path(job.job_id).unlink(missing_ok=True)
            return [(job.job_id, job.payload_path) for job in expired]

    def _list_jobs(self, status: str | None = None) -> builtins.list[ReviewJob]:
        with self._job_lock:
            if not self._jobs_dir().exists():
                return []
            jobs: builtins.list[ReviewJob] = []
            for path in self._jobs_dir().glob("*.json"):
                try:
                    job = ReviewJob.model_validate_json(path.read_text(encoding="utf-8"))
                except Exception:  # noqa: BLE001
                    logger.exception("跳过损坏任务文件: %s", path)
                    continue
                if status is None or job.status.value == status:
                    jobs.append(job)
            return sorted(jobs, key=lambda item: item.created_at)

    def _count_jobs_by_status(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for job in self._list_jobs():
            counts[job.status.value] = counts.get(job.status.value, 0) + 1
        return counts

    def _list_terminal_job_payloads(self, limit: int = 100) -> builtins.list[tuple[str, str]]:
        """Return completed job payloads that still need filesystem cleanup."""
        with self._job_lock:
            return [
                (job.job_id, job.payload_path)
                for job in self._list_jobs()
                if job.status in {JobStatus.SUCCEEDED, JobStatus.FAILED}
                and job.payload_path
            ][: max(0, int(limit))]

    def _mark_terminal_job_payload_cleaned(self, job_id: str, payload_path: str) -> bool:
        with self._job_lock:
            job = self._get_job(job_id)
            if (
                job is None
                or job.status not in {JobStatus.SUCCEEDED, JobStatus.FAILED}
                or job.payload_path != payload_path
            ):
                return False
            job.payload_path = None
            self._save_job(job)
            return True

    def enqueue_job_payload_cleanup(
        self,
        cleanup_id: str,
        payload_path: str,
        report_id: str | None = None,
    ) -> None:
        with self._job_lock:
            directory = self._payload_cleanup_dir()
            directory.mkdir(parents=True, exist_ok=True)
            _write_json_atomic(
                self._payload_cleanup_path(cleanup_id),
                {
                    "cleanup_id": cleanup_id,
                    "payload_path": payload_path,
                    "report_id": report_id,
                    "attempts": 0,
                    "next_attempt_at": datetime.now(timezone.utc).isoformat(),
                    "created_at": datetime.now(timezone.utc).isoformat(),
                },
            )

    def _list_job_payload_cleanups(self, limit: int = 100) -> builtins.list[tuple[str, str]]:
        now = datetime.now(timezone.utc)
        with self._job_lock:
            directory = self._payload_cleanup_dir()
            if not directory.exists():
                return []
            records: builtins.list[dict] = []
            for path in directory.glob("*.json"):
                try:
                    record = json.loads(path.read_text(encoding="utf-8"))
                    due = datetime.fromisoformat(record["next_attempt_at"])
                    if due <= now:
                        records.append(record)
                except (OSError, KeyError, TypeError, ValueError, json.JSONDecodeError):
                    logger.exception("跳过损坏载荷清理记录: %s", path)
            records.sort(key=lambda item: (item.get("next_attempt_at", ""), item.get("created_at", "")))
            return [
                (str(item["cleanup_id"]), str(item["payload_path"]))
                for item in records[: max(0, int(limit))]
            ]

    def _complete_job_payload_cleanup(self, cleanup_id: str) -> bool:
        with self._job_lock:
            path = self._payload_cleanup_path(cleanup_id)
            existed = path.exists()
            path.unlink(missing_ok=True)
            return existed

    def _complete_job_payload_cleanup_by_path(self, payload_path: str) -> int:
        removed = 0
        with self._job_lock:
            directory = self._payload_cleanup_dir()
            if not directory.exists():
                return 0
            for path in directory.glob("*.json"):
                try:
                    record = json.loads(path.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError):
                    continue
                if str(record.get("payload_path") or "") == payload_path:
                    path.unlink(missing_ok=True)
                    removed += 1
        return removed

    def _fail_job_payload_cleanup(self, cleanup_id: str, error: str) -> bool:
        with self._job_lock:
            path = self._payload_cleanup_path(cleanup_id)
            if not path.exists():
                return False
            try:
                record = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                logger.exception("载荷清理记录读取失败: %s", path)
                return False
            attempts = int(record.get("attempts", 0)) + 1
            delay = min(3600, 5 * (2 ** min(attempts - 1, 9)))
            record["attempts"] = attempts
            record["last_error"] = str(error)[:500]
            record["next_attempt_at"] = (
                datetime.now(timezone.utc) + timedelta(seconds=delay)
            ).isoformat()
            _write_json_atomic(path, record)
            return True

    def _claim_job(self, job_id: str, worker_id: str, lease_seconds: int = 300) -> ReviewJob | None:
        with self._job_lock:
            job = self._get_job(job_id)
            if job is None or not _job_is_claimable(job):
                return None
            _mark_job_claimed(job, worker_id, lease_seconds)
            self._save_job(job)
            return job

    def _claim_jobs(self, limit: int, worker_id: str, lease_seconds: int = 300) -> builtins.list[ReviewJob]:
        with self._job_lock:
            claimed: builtins.list[ReviewJob] = []
            for job in self._list_jobs():
                if len(claimed) >= max(0, limit):
                    break
                if not _job_is_claimable(job):
                    continue
                _mark_job_claimed(job, worker_id, lease_seconds)
                self._save_job(job)
                claimed.append(job)
            return claimed

    def _sweep_exhausted_jobs(self) -> int:
        with self._job_lock:
            changed = 0
            now = datetime.now(timezone.utc)
            for job in self._list_jobs():
                if (
                    job.status == JobStatus.RUNNING
                    and job.attempts >= job.max_attempts
                    and (job.lease_expires_at is None or job.lease_expires_at <= now)
                ):
                    _mark_job_dead_letter(job, now)
                    self._save_job(job)
                    self._add_audit(
                        "job.dead_letter",
                        "review_job",
                        job.job_id,
                        {"reason": "retry_exhausted", "attempts": job.attempts},
                    )
                    changed += 1
            return changed

    def _create_job_idempotently(
        self,
        job: ReviewJob,
        key_hash: str,
        fingerprint: str,
    ) -> tuple[ReviewJob, bool]:
        with self._job_lock:
            path = self.root / "job_idempotency.json"
            mapping = {}
            if path.exists():
                try:
                    mapping = json.loads(path.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError):
                    mapping = {}
            existing = mapping.get(key_hash)
            if existing:
                if existing.get("fingerprint") != fingerprint:
                    raise ValueError("idempotency key conflicts with another request")
                existing_job = self._get_job(str(existing.get("job_id")))
                if existing_job is not None:
                    return existing_job, False
            self._save_job(job)
            mapping[key_hash] = {"fingerprint": fingerprint, "job_id": job.job_id}
            self.root.mkdir(parents=True, exist_ok=True)
            _write_json_atomic(path, mapping)
            return job, True

    def _requeue_job(self, job_id: str, additional_attempts: int = 3) -> ReviewJob | None:
        with self._job_lock:
            job = self._get_job(job_id)
            if job is None or job.status != JobStatus.DEAD_LETTER:
                return None
            _mark_job_requeued(job, additional_attempts)
            self._save_job(job)
            return job

    def _heartbeat_job(self, job_id: str, worker_id: str, lease_seconds: int = 300) -> bool:
        """Renew a running job lease only while ``worker_id`` still owns it."""
        with self._job_lock:
            job = self._get_job(job_id)
            if job is None or not _job_lease_is_active(job, worker_id):
                return False
            now = datetime.now(timezone.utc)
            job.heartbeat_at = now
            job.lease_expires_at = now + timedelta(seconds=max(1, lease_seconds))
            job.updated_at = now
            self._save_job(job)
            return True

    def _update_job_if_owner(self, job: ReviewJob, worker_id: str) -> bool:
        """Persist a worker result only if the current running lease is still owned."""
        with self._job_lock:
            current = self._get_job(job.job_id)
            if current is None or not _job_lease_is_active(current, worker_id):
                return False
            self._save_job(job)
            return True

    def _delete_jobs_for_report(self, report_id: str) -> int:
        if not self._jobs_dir().exists():
            return 0
        removed = 0
        for path in self._jobs_dir().glob("*.json"):
            try:
                job = ReviewJob.model_validate_json(path.read_text(encoding="utf-8"))
            except Exception:  # noqa: BLE001
                continue
            if job.report_id == report_id:
                if job.payload_path:
                    self.enqueue_job_payload_cleanup(
                        job.job_id, job.payload_path, report_id
                    )
                path.unlink(missing_ok=True)
                removed += 1
        return removed

    # -- audit(JSONL 追加) -- #
    def _audit_path(self) -> Path:
        return self.root / "audit_log.jsonl"

    def _add_audit(
        self, action: str, resource_type: str, resource_id: str, detail: dict | None = None
    ) -> AuditLogEntry:
        with self._audit_lock:
            self.root.mkdir(parents=True, exist_ok=True)
            path = self._audit_path()
            created_at = datetime.now(timezone.utc)
            entry = AuditLogEntry(
                id=int(created_at.timestamp() * 1_000_000),
                action=action,
                resource_type=resource_type,
                resource_id=resource_id,
                detail=detail or {},
                request_id=(detail or {}).get("request_id"),
                request_method=(detail or {}).get("request_method"),
                request_path=(detail or {}).get("request_path"),
                created_at=created_at,
            )
            with path.open("a", encoding="utf-8") as f:
                f.write(entry.model_dump_json() + "\n")
            return entry

    def _list_audit_logs(self, limit: int = 50) -> builtins.list[AuditLogEntry]:
        limit = max(1, min(int(limit), 500))
        path = self._audit_path()
        if not path.exists():
            return []
        entries: builtins.list[AuditLogEntry] = []
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                entries.append(AuditLogEntry.model_validate_json(line))
            except Exception:  # noqa: BLE001
                continue
        return list(reversed(entries))[:limit]


class InMemoryStore:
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
            jobs = [self._jobs[task_id] for task_id, linked in self._contract_tasks.items()
                    if linked == contract_id and task_id in self._jobs]
            job = max(jobs, key=lambda item: (item.created_at, item.job_id), default=None)
            return job.model_copy(deep=True) if job else None

    def _list_contracts(self, *, limit: int = 100, cursor: str | None = None) -> dict:
        with self._lock:
            records = [contract_list_item(record, self._get_latest_contract_task(record.contract_id))
                       for record in self._contracts.values()]
        return paginate_items(records, limit=limit, cursor=cursor,
                              id_key="contract_id", descending=True)

    def _save_agent_execution(self, record: AgentExecutionRecord) -> None:
        if record.tenant_id != "default":
            raise ValueError("local store is single tenant")
        with self._lock:
            if record.execution_id in self._agent_executions:
                raise ConflictError("Agent 执行 ID 已存在")
            self._agent_executions[record.execution_id] = record.model_copy(deep=True)

    def _list_agent_executions(self, task_id: str) -> builtins.list[AgentExecutionRecord]:
        with self._lock:
            records = [record.model_copy(deep=True) for record in self._agent_executions.values()
                       if record.task_id == task_id]
        return sorted(records, key=lambda record: (record.created_at, record.execution_id))

    # -- reports -- #
    def _save_report(self, report: ReviewReport) -> None:
        with self._lock:
            if report.report_id in self._reports:
                raise ConflictError("报告 ID 已存在，拒绝覆盖已有报告")
            self._reports[report.report_id] = report.model_copy(deep=True)

    def _save_report_if_revision(self, report: ReviewReport, expected_revision: int) -> bool:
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

    def _purge_expired_dead_letter_jobs(self, before: datetime) -> builtins.list[tuple[str, str | None]]:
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

    def _claim_job(self, job_id: str, worker_id: str, lease_seconds: int = 300) -> ReviewJob | None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None or not _job_is_claimable(job):
                return None
            claimed = job.model_copy(deep=True)
            _mark_job_claimed(claimed, worker_id, lease_seconds)
            self._jobs[job_id] = claimed.model_copy(deep=True)
            return claimed

    def _claim_jobs(self, limit: int, worker_id: str, lease_seconds: int = 300) -> builtins.list[ReviewJob]:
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
                    and (stored.lease_expires_at is None or stored.lease_expires_at <= now)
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

    def _requeue_job(self, job_id: str, additional_attempts: int = 3) -> ReviewJob | None:
        with self._lock:
            stored = self._jobs.get(job_id)
            if stored is None or stored.status != JobStatus.DEAD_LETTER:
                return None
            job = stored.model_copy(deep=True)
            _mark_job_requeued(job, additional_attempts)
            self._jobs[job_id] = job.model_copy(deep=True)
            return job

    def _heartbeat_job(self, job_id: str, worker_id: str, lease_seconds: int = 300) -> bool:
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

    def _count_jobs_by_status(self) -> dict[str, int]:
        with self._lock:
            counts: dict[str, int] = {}
            for job in self._jobs.values():
                counts[job.status.value] = counts.get(job.status.value, 0) + 1
            return counts

    def _list_terminal_job_payloads(self, limit: int = 100) -> builtins.list[tuple[str, str]]:
        with self._lock:
            return [
                (job.job_id, job.payload_path)
                for job in self._jobs.values()
                if job.status in {JobStatus.SUCCEEDED, JobStatus.FAILED}
                and job.payload_path
            ][: max(0, int(limit))]

    def _mark_terminal_job_payload_cleaned(self, job_id: str, payload_path: str) -> bool:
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

    def _list_job_payload_cleanups(self, limit: int = 100) -> builtins.list[tuple[str, str]]:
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
        self, action: str, resource_type: str, resource_id: str, detail: dict | None = None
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


def _job_is_claimable(job: ReviewJob) -> bool:
    now = datetime.now(timezone.utc)
    if job.attempts >= job.max_attempts:
        return False
    if job.status.value == "queued":
        return job.next_run_at is None or job.next_run_at <= now
    if job.status.value != "running":
        return False
    if job.lease_expires_at is None:
        return True
    return job.lease_expires_at <= now


def _write_json_atomic(path: Path, payload: object) -> None:
    with tempfile.NamedTemporaryFile(
        "w",
        encoding="utf-8",
        dir=path.parent,
        delete=False,
        prefix=f".{path.stem}.",
        suffix=".tmp",
    ) as tmp:
        json.dump(payload, tmp, ensure_ascii=False, indent=2)
        tmp_path = Path(tmp.name)
    tmp_path.replace(path)


def _job_lease_is_active(job: ReviewJob, worker_id: str) -> bool:
    return (
        job.status == JobStatus.RUNNING
        and job.lease_owner == worker_id
        and job.lease_expires_at is not None
        and job.lease_expires_at > datetime.now(timezone.utc)
    )


def _mark_job_claimed(job: ReviewJob, worker_id: str, lease_seconds: int) -> None:
    now = datetime.now(timezone.utc)
    job.status = JobStatus.RUNNING
    job.attempts += 1
    job.next_run_at = None
    job.lease_owner = worker_id
    job.lease_expires_at = now + timedelta(seconds=max(1, lease_seconds))
    job.heartbeat_at = now
    job.updated_at = now


def _mark_job_dead_letter(job: ReviewJob, now: datetime | None = None) -> None:
    timestamp = now or datetime.now(timezone.utc)
    job.status = JobStatus.DEAD_LETTER
    job.error = "审查任务多次重试后仍失败"
    job.last_error_code = job.last_error_code or "retry_exhausted"
    job.last_error_at = timestamp
    job.dead_lettered_at = timestamp
    job.lease_owner = None
    job.lease_expires_at = None
    job.updated_at = timestamp


def _mark_job_requeued(job: ReviewJob, additional_attempts: int) -> None:
    now = datetime.now(timezone.utc)
    job.status = JobStatus.QUEUED
    job.max_attempts = job.attempts + max(1, additional_attempts)
    job.next_run_at = now
    job.error = None
    job.dead_lettered_at = None
    job.lease_owner = None
    job.lease_expires_at = None
    job.updated_at = now
