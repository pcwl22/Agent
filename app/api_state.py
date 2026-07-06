"""Shared API process-local cache state."""
from __future__ import annotations

from app.models import ReviewJob

# 任务内存 cache 只做加速;真实任务状态由 store 负责。
JOBS: dict[str, ReviewJob] = {}
