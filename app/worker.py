"""Dedicated worker process for persisted review jobs."""
from __future__ import annotations

import argparse
import hashlib
import re
import signal
import time
import uuid
from collections.abc import Sequence
from typing import Any

from prometheus_client import start_http_server

from app import metrics
from app.config import settings
from app.logger import get_logger
from app.runtime import close_store, get_agent_for_tenant, get_store
from app.services.job_execution import run_queued_jobs_once

logger = get_logger("worker")


class WorkerConfigurationError(RuntimeError):
    """Worker cannot start because its tenant/storage configuration is invalid."""

# 全局标志用于优雅关机
_shutdown_requested = False


def _non_negative_int(value: str) -> int:
    parsed = int(value)
    if parsed < 0:
        raise argparse.ArgumentTypeError("must be >= 0")
    return parsed


def _non_negative_float(value: str) -> float:
    parsed = float(value)
    if parsed < 0:
        raise argparse.ArgumentTypeError("must be >= 0")
    return parsed


def _positive_int(value: str) -> int:
    parsed = int(value)
    if parsed <= 0:
        raise argparse.ArgumentTypeError("must be > 0")
    return parsed


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Run persisted contract review jobs")
    parser.add_argument("--once", action="store_true", help="claim and run one batch, then exit")
    parser.add_argument("--limit", type=_non_negative_int, default=10, help="jobs claimed per batch")
    parser.add_argument(
        "--tenant-quantum", type=_positive_int,
        help="maximum consecutive jobs per tenant within a batch; e.g. 1 for interleaving",
    )
    parser.add_argument(
        "--poll-seconds",
        type=_non_negative_float,
        default=5.0,
        help="delay between polling batches",
    )
    return parser


def _worker_id_for_tenant(base_worker_id: str, tenant_id: str) -> str:
    safe_tenant = re.sub(r"[^A-Za-z0-9_.-]", "_", tenant_id).strip("._") or "tenant"
    digest = hashlib.sha256(tenant_id.encode("utf-8")).hexdigest()[:8]
    return f"{base_worker_id}-{safe_tenant[:24]}-{digest}"


def _store_for_tenant(root_store: Any, tenant_id: str) -> Any:
    for_tenant = getattr(root_store, "for_tenant", None)
    if callable(for_tenant):
        return for_tenant(tenant_id)
    if tenant_id == "default":
        return root_store
    raise WorkerConfigurationError(
        "A tenant-aware store is required when WORKER_TENANT_IDS contains non-default tenants"
    )


def _shutdown_handler(signum: int, frame) -> None:
    """处理 SIGTERM/SIGINT 信号,标记优雅关机。"""
    global _shutdown_requested
    signal_name = "SIGTERM" if signum == signal.SIGTERM else "SIGINT"
    logger.info("收到 %s 信号,准备优雅关机(等待当前批次完成)...", signal_name)
    _shutdown_requested = True


def main(argv: Sequence[str] | None = None) -> int:
    global _shutdown_requested
    args = build_parser().parse_args(argv)
    settings.validate_security()

    # 注册信号处理器
    signal.signal(signal.SIGTERM, _shutdown_handler)
    signal.signal(signal.SIGINT, _shutdown_handler)

    if settings.worker_metrics_port:
        start_http_server(
            settings.worker_metrics_port,
            addr=settings.worker_metrics_bind,
        )
    base_worker_id = f"worker-{uuid.uuid4().hex[:12]}"
    root_store = get_store()
    for tenant_id in settings.worker_tenants:
        metrics.worker_inflight_jobs.labels(tenant_id=tenant_id).set(0)
        metrics.worker_last_poll_timestamp_seconds.labels(tenant_id=tenant_id).set(0)
        metrics.worker_lease_heartbeat_timestamp_seconds.labels(tenant_id=tenant_id).set(0)
        metrics.job_queue_snapshot_timestamp_seconds.labels(tenant_id=tenant_id).set(0)
    logger.info(
        "任务 worker 已启动: %s tenants=%s metrics=%s:%s",
        base_worker_id,
        ",".join(settings.worker_tenants),
        settings.worker_metrics_bind,
        settings.worker_metrics_port or "disabled",
    )
    try:
        while not _shutdown_requested:
            remaining = dict.fromkeys(settings.worker_tenants, args.limit)
            while remaining and not _shutdown_requested:
                for tenant_id in list(remaining):
                    # Yield after each slice without sleeping between tenants.
                    if _shutdown_requested:
                        logger.info("关机信号已触发,停止领取新任务")
                        break
                    limit = min(remaining[tenant_id], args.tenant_quantum or args.limit)
                    tenant_store = _store_for_tenant(root_store, tenant_id)
                    worker_id = _worker_id_for_tenant(base_worker_id, tenant_id)
                    try:
                        processed = run_queued_jobs_once(
                            limit,
                            store=tenant_store,
                            agent=get_agent_for_tenant(tenant_id),
                            worker_id=worker_id,
                        )
                    finally:
                        if tenant_store is not root_store and hasattr(tenant_store, "close"):
                            tenant_store.close()
                    remaining[tenant_id] -= processed
                    if processed < limit or remaining[tenant_id] <= 0:
                        del remaining[tenant_id]
                    log_method = logger.info if processed else logger.debug
                    log_method(
                        "worker 批次完成: worker=%s tenant=%s processed=%s",
                        worker_id,
                        tenant_id,
                        processed,
                    )
            if args.once:
                return 0
            if not _shutdown_requested:
                time.sleep(args.poll_seconds)

        logger.info("任务 worker 优雅关机完成: %s", base_worker_id)
        return 0
    except WorkerConfigurationError:
        # Configuration errors are actionable by the caller and must not be
        # flattened into the generic runtime failure exit code.
        raise
    except Exception as exc:
        logger.exception("worker 异常退出: %s", exc)
        return 1
    finally:
        close_store()


if __name__ == "__main__":  # pragma: no cover - CLI entry point
    raise SystemExit(main())
