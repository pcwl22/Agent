"""Operating-system resource limits for untrusted document parser workers."""
from __future__ import annotations

from app.config import settings


def apply_parser_resource_limits() -> None:
    """Apply hard limits where supported (production containers run on Linux)."""
    try:
        import resource
    except ImportError:
        return

    memory_bytes = settings.parser_memory_limit_mb * 1024 * 1024
    resource.setrlimit(resource.RLIMIT_AS, (memory_bytes, memory_bytes))
    cpu_seconds = settings.parser_cpu_limit_seconds
    resource.setrlimit(resource.RLIMIT_CPU, (cpu_seconds, cpu_seconds))
