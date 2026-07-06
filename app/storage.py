"""Persistent report storage.

MVP used an in-memory dict, which loses reports on restart. This JSON-backed
store is intentionally small and boring: one report per file, atomic replace on
write, and Pydantic validation on load.
"""
from __future__ import annotations

import json
import re
import tempfile
import threading
from datetime import datetime, timezone
from pathlib import Path

from app.logger import get_logger
from app.models import AuditLogEntry, ReviewJob, ReviewReport

logger = get_logger(__name__)


class JsonReportStore:
    """File-backed report store for production-friendly persistence."""

    def __init__(self, root: str | Path) -> None:
        self.root = Path(root)
        self._audit_lock = threading.RLock()

    def save(self, report: ReviewReport) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        target = self._path(report.report_id)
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

    def get(self, report_id: str) -> ReviewReport | None:
        path = self._path(report_id)
        if not path.exists():
            return None
        try:
            return ReviewReport.model_validate_json(path.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            logger.exception("报告读取失败: %s", path)
            return None

    def list(self) -> list[ReviewReport]:
        if not self.root.exists():
            return []
        reports: list[ReviewReport] = []
        for path in sorted(self.root.glob("*.json")):
            try:
                reports.append(
                    ReviewReport.model_validate_json(path.read_text(encoding="utf-8"))
                )
            except Exception:  # noqa: BLE001
                logger.exception("跳过损坏报告文件: %s", path)
        return sorted(reports, key=lambda r: r.created_at, reverse=True)

    def delete(self, report_id: str) -> bool:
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
    def save_report(self, report: ReviewReport) -> None:
        self.save(report)

    def get_report(self, report_id: str) -> ReviewReport | None:
        return self.get(report_id)

    def list_reports(self) -> list[ReviewReport]:
        return self.list()

    def delete_report(self, report_id: str) -> bool:
        return self.delete(report_id)

    # -- async jobs(文件持久化,重启后仍可查状态) -- #
    def _jobs_dir(self) -> Path:
        return self.root / "jobs"

    def _job_path(self, job_id: str) -> Path:
        safe = re.sub(r"[^A-Za-z0-9_.-]", "_", job_id).strip("._") or "job"
        return self._jobs_dir() / f"{safe}.json"

    def save_job(self, job: ReviewJob) -> None:
        self._jobs_dir().mkdir(parents=True, exist_ok=True)
        target = self._job_path(job.job_id)
        with tempfile.NamedTemporaryFile(
            "w", encoding="utf-8", dir=self._jobs_dir(), delete=False,
            prefix=f".{target.stem}.", suffix=".tmp",
        ) as tmp:
            tmp.write(job.model_dump_json(indent=2))
            tmp_path = Path(tmp.name)
        tmp_path.replace(target)

    def get_job(self, job_id: str) -> ReviewJob | None:
        path = self._job_path(job_id)
        if not path.exists():
            return None
        try:
            return ReviewJob.model_validate_json(path.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            logger.exception("任务读取失败: %s", path)
            return None

    def list_jobs(self, status: str | None = None) -> list[ReviewJob]:
        if not self._jobs_dir().exists():
            return []
        jobs: list[ReviewJob] = []
        for path in self._jobs_dir().glob("*.json"):
            try:
                job = ReviewJob.model_validate_json(path.read_text(encoding="utf-8"))
            except Exception:  # noqa: BLE001
                logger.exception("跳过损坏任务文件: %s", path)
                continue
            if status is None or job.status.value == status:
                jobs.append(job)
        return sorted(jobs, key=lambda item: item.created_at)

    def delete_jobs_for_report(self, report_id: str) -> int:
        if not self._jobs_dir().exists():
            return 0
        removed = 0
        for path in self._jobs_dir().glob("*.json"):
            try:
                job = ReviewJob.model_validate_json(path.read_text(encoding="utf-8"))
            except Exception:  # noqa: BLE001
                continue
            if job.report_id == report_id:
                path.unlink(missing_ok=True)
                removed += 1
        return removed

    # -- audit(JSONL 追加) -- #
    def _audit_path(self) -> Path:
        return self.root / "audit_log.jsonl"

    def add_audit(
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
                created_at=created_at,
            )
            with path.open("a", encoding="utf-8") as f:
                f.write(entry.model_dump_json() + "\n")
            return entry

    def list_audit_logs(self, limit: int = 50) -> list[AuditLogEntry]:
        limit = max(1, min(int(limit), 500))
        path = self._audit_path()
        if not path.exists():
            return []
        entries: list[AuditLogEntry] = []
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
        self._jobs: dict[str, ReviewJob] = {}
        self._audit: list[AuditLogEntry] = []
        self._audit_seq = 0
        self._lock = threading.RLock()

    # -- reports -- #
    def save_report(self, report: ReviewReport) -> None:
        with self._lock:
            self._reports[report.report_id] = report.model_copy(deep=True)

    def get_report(self, report_id: str) -> ReviewReport | None:
        with self._lock:
            report = self._reports.get(report_id)
            return report.model_copy(deep=True) if report else None

    def list_reports(self) -> list[ReviewReport]:
        with self._lock:
            reports = [r.model_copy(deep=True) for r in self._reports.values()]
        return sorted(reports, key=lambda r: r.created_at, reverse=True)

    def delete_report(self, report_id: str) -> bool:
        with self._lock:
            return self._reports.pop(report_id, None) is not None

    # -- async jobs -- #
    def save_job(self, job: ReviewJob) -> None:
        with self._lock:
            self._jobs[job.job_id] = job.model_copy(deep=True)

    def get_job(self, job_id: str) -> ReviewJob | None:
        with self._lock:
            job = self._jobs.get(job_id)
            return job.model_copy(deep=True) if job else None

    def list_jobs(self, status: str | None = None) -> list[ReviewJob]:
        with self._lock:
            jobs = [job.model_copy(deep=True) for job in self._jobs.values()]
        if status is not None:
            jobs = [job for job in jobs if job.status.value == status]
        return sorted(jobs, key=lambda item: item.created_at)

    def delete_jobs_for_report(self, report_id: str) -> int:
        with self._lock:
            ids = [jid for jid, job in self._jobs.items() if job.report_id == report_id]
            for jid in ids:
                self._jobs.pop(jid, None)
            return len(ids)

    # -- audit -- #
    def add_audit(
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
                created_at=datetime.now(timezone.utc),
            )
            self._audit.append(entry)
            return entry.model_copy(deep=True)

    def list_audit_logs(self, limit: int = 50) -> list[AuditLogEntry]:
        limit = max(1, min(int(limit), 500))
        with self._lock:
            return [e.model_copy(deep=True) for e in reversed(self._audit)][:limit]
