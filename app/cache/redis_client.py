"""Redis-backed cache with a bounded local fallback for development."""
from __future__ import annotations

import json
import re
import threading
import time
from collections import OrderedDict
from functools import lru_cache
from typing import Any

from app.config import settings
from app.logger import get_logger


logger = get_logger(__name__)


class RuntimeCache:
    def __init__(self, url: str = "", *, max_entries: int = 2048) -> None:
        self._client: Any | None = None
        self._items: OrderedDict[str, tuple[float, str]] = OrderedDict()
        self._lock = threading.RLock()
        self._max_entries = max(1, max_entries)
        if url:
            import redis  # type: ignore[import-untyped]

            self._client = redis.Redis.from_url(
                url, socket_connect_timeout=1, socket_timeout=1, decode_responses=True
            )

    def get_json(self, key: str) -> Any | None:
        if self._client is not None:
            try:
                value = self._client.get(key)
                return json.loads(value) if value is not None else None
            except Exception as exc:  # noqa: BLE001
                logger.warning("Redis read unavailable: %s", type(exc).__name__)
        with self._lock:
            entry = self._items.get(key)
            if entry is None:
                return None
            expires_at, payload = entry
            if expires_at <= time.monotonic():
                del self._items[key]
                return None
            self._items.move_to_end(key)
            return json.loads(payload)

    def set_json(self, key: str, value: Any, *, ttl_seconds: int = 3600) -> None:
        payload = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
        if self._client is not None:
            try:
                self._client.setex(key, max(1, ttl_seconds), payload)
                return
            except Exception as exc:  # noqa: BLE001
                logger.warning("Redis write unavailable: %s", type(exc).__name__)
        with self._lock:
            self._items[key] = (time.monotonic() + max(1, ttl_seconds), payload)
            self._items.move_to_end(key)
            while len(self._items) > self._max_entries:
                self._items.popitem(last=False)


@lru_cache(maxsize=1)
def get_runtime_cache() -> RuntimeCache:
    return RuntimeCache(settings.redis_url, max_entries=settings.llm_cache_max_entries)


def agent_run_key(tenant_id: str, task_id: str) -> str:
    return f"agent_run:{tenant_id}:{task_id}"


def agent_step_key(tenant_id: str, task_id: str, agent_name: str) -> str:
    return f"agent_step:{tenant_id}:{task_id}:{agent_name}"


def set_agent_run_status(
    tenant_id: str, task_id: str, *, agent_name: str, status: str, duration_ms: float | None = None
) -> None:
    """Cache only operational metadata; never contract text or model output."""
    if not re.fullmatch(r"[a-z_]{1,64}", agent_name):
        raise ValueError("invalid agent name")
    if status not in {"waiting", "running", "completed", "failed"}:
        raise ValueError("invalid agent status")
    payload = {"agent_name": agent_name, "status": status, "duration_ms": duration_ms}
    cache = get_runtime_cache()
    cache.set_json(agent_run_key(tenant_id, task_id), payload, ttl_seconds=3600)
    cache.set_json(agent_step_key(tenant_id, task_id, agent_name), payload, ttl_seconds=3600)


def get_agent_run_status(tenant_id: str, task_id: str) -> dict[str, Any] | None:
    value = get_runtime_cache().get_json(agent_run_key(tenant_id, task_id))
    return value if isinstance(value, dict) else None


def get_agent_step_status(
    tenant_id: str, task_id: str, agent_name: str
) -> dict[str, Any] | None:
    value = get_runtime_cache().get_json(agent_step_key(tenant_id, task_id, agent_name))
    return value if isinstance(value, dict) else None
