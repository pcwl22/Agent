"""Compatibility imports for single-tenant local persistence adapters.

Implementations live in app.repositories.local; keep this import path for
existing callers and runtime configuration.
"""

from app.repositories.local.json_store import JsonReportStore
from app.repositories.local.memory_store import InMemoryStore

__all__ = ["JsonReportStore", "InMemoryStore"]
