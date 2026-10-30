"""Single-process admission for local adapters; PostgreSQL owns production atomicity."""

from contextlib import ExitStack, contextmanager
from copy import deepcopy
import json

from app.models import JobStatus
from app.ports.errors import AuditWriteError, JobQueueFull


class LocalJobAdmission:
    @contextmanager
    def _admission_transaction(self, job_id):
        with ExitStack() as stack:
            if hasattr(self, "root"):
                for lock in (self._job_lock, self._report_lock, self._audit_lock):
                    stack.enter_context(lock)
                paths = (
                    self._job_path(job_id),
                    self.root / "job_idempotency.json",
                    self._record_path("contract_task_links", job_id),
                    self._audit_path(),
                )
                backups = {
                    path: path.read_bytes() if path.exists() else None for path in paths
                }
                temporary = set(self._jobs_dir().glob(f".{job_id}.*.tmp"))
                try:
                    yield
                except Exception:
                    for path, contents in backups.items():
                        if contents is None:
                            path.unlink(missing_ok=True)
                        else:
                            path.write_bytes(contents)
                    for path in (
                        set(self._jobs_dir().glob(f".{job_id}.*.tmp")) - temporary
                    ):
                        path.unlink(missing_ok=True)
                    raise
            else:
                stack.enter_context(self._lock)
                names = (
                    "_jobs",
                    "_job_idempotency",
                    "_contract_tasks",
                    "_audit",
                    "_audit_seq",
                )
                backups = {name: deepcopy(getattr(self, name)) for name in names}
                try:
                    yield
                except Exception:
                    for name, value in backups.items():
                        setattr(self, name, value)
                    raise

    def _admission_replay(self, key_hash, fingerprint):
        if hasattr(self, "root"):
            path = self.root / "job_idempotency.json"
            mapping = (
                json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
            )
            existing = mapping.get(key_hash)
            if existing is None:
                return None
            previous, job_id = existing["fingerprint"], existing["job_id"]
        else:
            existing = self._job_idempotency.get(key_hash)
            if existing is None:
                return None
            previous, job_id = existing
        if previous != fingerprint:
            raise ValueError("idempotency key conflicts with another request")
        return self._get_job(job_id)

    def _check_local_job_capacity(self, limit):
        if (
            limit > 0
            and sum(
                j.status in {JobStatus.QUEUED, JobStatus.RUNNING}
                for j in self._list_jobs()
            )
            >= limit
        ):
            raise JobQueueFull("tenant async queue is full")

    def _admission_audit(self, audit):
        try:
            self._add_audit(
                audit["action"],
                audit["resource_type"],
                audit["resource_id"],
                audit["detail"],
            )
        except Exception as exc:
            raise AuditWriteError("关键审计日志写入失败") from exc

    def _admit_job_with_audit(
        self, job, audit, limit, *, key_hash=None, fingerprint=None, contract_id=None
    ):
        mapping_key = (
            f"contract:{contract_id}:{key_hash}"
            if contract_id is not None
            else key_hash
        )
        with self._admission_transaction(job.job_id):
            if key_hash is not None:
                existing = self._admission_replay(mapping_key, fingerprint)
                if existing is not None:
                    return existing, False
            self._check_local_job_capacity(limit)
            if key_hash is not None:
                job, created = self._create_job_idempotently(
                    job, mapping_key, fingerprint
                )
            else:
                self._save_job(job)
                created = True
            if contract_id is not None:
                self._link_contract_task(contract_id, job.job_id)
            self._admission_audit(audit)
            return job, created

    def _requeue_job_with_admission(self, job_id, additional_attempts, audit, limit):
        with self._admission_transaction(job_id):
            current = self._get_job(job_id)
            if current is None or current.status != JobStatus.DEAD_LETTER:
                return None
            self._check_local_job_capacity(limit)
            job = self._requeue_job(job_id, additional_attempts)
            self._admission_audit(audit)
            return job
