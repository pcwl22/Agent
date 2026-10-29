"""A tenant-scoped, point-in-time queue census (not per-worker job counts)."""

from typing import TypedDict


class JobQueueSnapshot(TypedDict):
    queued: int
    running: int
    dead_letter: int
    ready: int
    deferred: int
    active_running: int
    expired_running: int
    oldest_ready_age_seconds: float
    observed_at: float
