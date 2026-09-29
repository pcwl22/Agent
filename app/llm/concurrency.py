"""Process-wide LLM capacity limits shared by all model adapters."""
from __future__ import annotations

import threading
from collections.abc import Iterator
from contextlib import contextmanager

from app.config import settings


class LLMConcurrencyLimiter:
    def __init__(self, *, global_limit: int, tenant_limit: int) -> None:
        if global_limit < 1 or tenant_limit < 1:
            raise ValueError("LLM concurrency limits must be >= 1")
        self.global_limit = global_limit
        self.tenant_limit = tenant_limit
        self._global = threading.BoundedSemaphore(global_limit)
        self._tenant_lock = threading.Lock()
        self._tenants: dict[str, threading.BoundedSemaphore] = {}

    @contextmanager
    def slot(self, tenant_id: str) -> Iterator[None]:
        normalized_tenant = tenant_id.strip() or "default"
        with self._tenant_lock:
            tenant = self._tenants.setdefault(
                normalized_tenant, threading.BoundedSemaphore(self.tenant_limit)
            )
        tenant_acquired = False
        global_acquired = False
        try:
            # A busy tenant waits before occupying shared global capacity.
            tenant.acquire()
            tenant_acquired = True
            self._global.acquire()
            global_acquired = True
            yield
        finally:
            if global_acquired:
                self._global.release()
            if tenant_acquired:
                tenant.release()


PROCESS_LLM_CONCURRENCY_LIMITER = LLMConcurrencyLimiter(
    global_limit=settings.llm_global_max_concurrency,
    tenant_limit=settings.llm_tenant_max_concurrency,
)
