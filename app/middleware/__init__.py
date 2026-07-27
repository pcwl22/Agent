"""Middleware package."""
from __future__ import annotations

from app.middleware.metrics_middleware import MetricsMiddleware

__all__ = ["MetricsMiddleware"]
