"""Runtime primitives shared by API-triggered and dedicated job workers."""
from __future__ import annotations

import random
import threading
import time

from app import metrics
from app.logger import get_logger
from app.ports.views import StoreWithViews

logger = get_logger(__name__)


def calculate_retry_delay(
    attempt: int,
    *,
    base_seconds: float,
    max_seconds: float,
    jitter_ratio: float,
    random_value: float | None = None,
) -> float:
    raw = min(max_seconds, base_seconds * (2 ** max(0, attempt - 1)))
    jitter = max(0.0, min(1.0, jitter_ratio))
    if jitter == 0:
        return raw
    value = random.random() if random_value is None else max(0.0, min(1.0, random_value))
    return min(max_seconds, raw * ((1 - jitter) + (2 * jitter * value)))


class JobLeaseHeartbeat:
    """Keep a claimed job lease alive until review processing finishes."""

    def __init__(self, store: StoreWithViews, job_id: str, worker_id: str, lease_seconds: int) -> None:
        self.store: StoreWithViews = store
        self.job_id = job_id
        self.worker_id = worker_id
        self.lease_seconds = max(1, lease_seconds)
        self.ownership_lost = threading.Event()
        self._stop = threading.Event()
        self._thread = threading.Thread(
            target=self._run,
            name=f"job-heartbeat-{job_id}",
            daemon=True,
        )

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._thread.join(timeout=2)

    def _run(self) -> None:
        interval = max(0.1, min(30.0, self.lease_seconds / 3))
        while not self._stop.is_set():
            reason = "ownership_lost"
            try:
                renewed = self.store.views.jobs.heartbeat_job(
                    self.job_id,
                    self.worker_id,
                    self.lease_seconds,
                )
            except Exception:  # noqa: BLE001
                logger.exception("异步审查任务 heartbeat 失败: %s", self.job_id)
                renewed = False
                reason = "error"
            if not renewed:
                metrics.worker_lease_heartbeat_failures_total.labels(
                    tenant_id=getattr(self.store, "tenant_id", "default"), reason=reason,
                ).inc()
                self.ownership_lost.set()
                return
            metrics.worker_lease_heartbeat_timestamp_seconds.labels(
                tenant_id=getattr(self.store, "tenant_id", "default"),
            ).set(time.time())
            self._stop.wait(interval)
