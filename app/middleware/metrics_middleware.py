"""FastAPI middleware for Prometheus metrics collection."""
from __future__ import annotations

import time
from typing import Callable

from fastapi import Request, Response
from starlette.middleware.base import BaseHTTPMiddleware

from app.metrics import http_requests_total, http_request_duration_seconds


class MetricsMiddleware(BaseHTTPMiddleware):
    """收集 HTTP 请求指标的中间件。"""

    async def dispatch(self, request: Request, call_next: Callable) -> Response:
        # 跳过 metrics 端点自身，避免递归
        if request.url.path == "/metrics":
            return await call_next(request)

        start_time = time.perf_counter()
        tenant_id = "unknown"

        try:
            response = await call_next(request)
            status_code = response.status_code

            # 尝试从请求上下文获取租户 ID
            if hasattr(request.state, "tenant_id"):
                tenant_id = request.state.tenant_id

            return response
        except Exception:
            status_code = 500
            raise
        finally:
            duration = time.perf_counter() - start_time

            # 简化路径参数为模板形式，避免高基数
            path_template = self._get_path_template(request)

            http_requests_total.labels(
                method=request.method,
                endpoint=path_template,
                status_code=status_code,
                tenant_id=tenant_id,
            ).inc()

            http_request_duration_seconds.labels(
                method=request.method,
                endpoint=path_template,
                tenant_id=tenant_id,
            ).observe(duration)

    @staticmethod
    def _get_path_template(request: Request) -> str:
        """将实际路径转换为路由模板，降低基数。"""
        # 优先使用 FastAPI 的路由模板
        if request.scope.get("route"):
            return request.scope["route"].path
        # 回退到实际路径
        return request.url.path
