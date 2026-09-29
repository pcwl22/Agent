"""Durable checkpoints for queued work; memory checkpoints for local mode."""
from __future__ import annotations

from contextlib import contextmanager
from typing import Any, Iterator

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer

from app.config import settings


_SERIALIZER = JsonPlusSerializer(allowed_msgpack_modules=[
    ("app.models", "TraceStep"),
    ("app.models", "Clause"),
    ("app.models", "Finding"),
    ("app.models", "RiskSummary"),
    ("app.models", "ReviewReport"),
    ("app.review_roles", "ReviewRoleProfile"),
    ("app.rule_engine", "RuleExecutionSnapshot"),
])
_memory_saver = InMemorySaver(serde=_SERIALIZER)


@contextmanager
def review_checkpointer() -> Iterator[Any]:
    if not settings.database_url:
        yield _memory_saver
        return

    from langgraph.checkpoint.postgres import PostgresSaver
    from psycopg import Connection
    from psycopg.rows import dict_row

    with Connection.connect(
        settings.database_url, autocommit=True, prepare_threshold=0, row_factory=dict_row
    ) as conn:
        saver = PostgresSaver(conn, serde=_SERIALIZER)
        saver.setup()
        yield saver
