"""Step timing, trace recording and explicit failure fallback."""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import TypeVar, cast
from app.logger import get_logger
from app.models import TraceStep

T = TypeVar("T")
logger = get_logger(__name__)


def step(
    trace: list[TraceStep],
    name: str,
    fn: Callable[[], T],
    summary: Callable[[T], str],
    default: T | Callable[[], T] | None = None,
    error_code: str | None = None,
) -> T:
    """
    执行一个流水线步骤:记录耗时、写 trace、隔离异常。

    任一步失败时返回 default(若提供)并记入 trace,不让整条流水线崩溃。
    default 为 None 且失败时,异常向上抛出(用于不可恢复的关键步骤,如解析)。
    """
    t0 = time.perf_counter()
    try:
        result = fn()
        dur = (time.perf_counter() - t0) * 1000
        trace.append(
            TraceStep(
                step=name,
                detail=summary(result),
                status="success",
                duration_ms=round(dur, 1),
            )
        )
        return result
    except Exception:  # noqa: BLE001
        dur = (time.perf_counter() - t0) * 1000
        logger.exception("步骤 %s 失败", name)
        trace.append(
            TraceStep(
                step=name,
                detail="步骤执行失败，详细信息已记录到服务端日志",
                status="degraded" if default is not None else "failed",
                error_code=error_code,
                duration_ms=round(dur, 1),
            )
        )
        if default is not None:
            return cast(T, default() if callable(default) else default)
        raise


def mark_trace_degraded(
    trace: list[TraceStep],
    step: str,
    error_code: str,
) -> None:
    item = next((entry for entry in reversed(trace) if entry.step == step), None)
    if item is None:
        trace.append(
            TraceStep(
                step=step,
                detail="步骤发生降级，详细信息见统计字段",
                status="degraded",
                error_code=error_code,
            )
        )
        return
    item.status = "degraded"
    item.error_code = item.error_code or error_code
