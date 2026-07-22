"""Bounded process-local protection for the password login endpoint."""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from threading import RLock
import time


@dataclass
class _FailureState:
    failures: deque[float] = field(default_factory=deque)
    blocked_until: float = 0.0
    last_seen: float = 0.0


class LoginRateLimiter:
    """Track failed logins without retaining usernames or passwords."""

    def __init__(self, *, max_keys: int = 10_000) -> None:
        self._max_keys = max(100, int(max_keys))
        self._states: dict[str, _FailureState] = {}
        self._lock = RLock()

    def retry_after(
        self,
        key: str,
        *,
        max_failures: int,
        window_seconds: int,
        block_seconds: int,
        now: float | None = None,
    ) -> int | None:
        current = time.monotonic() if now is None else now
        with self._lock:
            state = self._states.get(key)
            if state is None:
                return None
            self._prune(state, current, window_seconds)
            state.last_seen = current
            if state.blocked_until > current:
                return max(1, int(state.blocked_until - current + 0.999))
            if not state.failures:
                self._states.pop(key, None)
            return None

    def record_failure(
        self,
        key: str,
        *,
        max_failures: int,
        window_seconds: int,
        block_seconds: int,
        now: float | None = None,
    ) -> None:
        current = time.monotonic() if now is None else now
        with self._lock:
            self._make_room(current, window_seconds)
            state = self._states.setdefault(key, _FailureState())
            self._prune(state, current, window_seconds)
            state.failures.append(current)
            state.last_seen = current
            if len(state.failures) >= max(1, max_failures):
                state.blocked_until = current + max(1, block_seconds)

    def record_success(self, key: str) -> None:
        with self._lock:
            self._states.pop(key, None)

    def reset(self) -> None:
        with self._lock:
            self._states.clear()

    def _prune(self, state: _FailureState, now: float, window_seconds: int) -> None:
        cutoff = now - max(1, window_seconds)
        while state.failures and state.failures[0] <= cutoff:
            state.failures.popleft()
        if state.blocked_until <= now:
            state.blocked_until = 0.0

    def _make_room(self, now: float, window_seconds: int) -> None:
        if len(self._states) < self._max_keys:
            return
        expired = [
            key
            for key, state in self._states.items()
            if state.blocked_until <= now and state.last_seen <= now - max(1, window_seconds)
        ]
        for key in expired:
            self._states.pop(key, None)
        if len(self._states) >= self._max_keys:
            oldest = min(self._states, key=lambda key: self._states[key].last_seen)
            self._states.pop(oldest, None)
