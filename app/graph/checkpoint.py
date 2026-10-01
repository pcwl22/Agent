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
def review_checkpointer(tenant_id: str = "default") -> Iterator[Any]:
    if not tenant_id or ":" in tenant_id:
        raise ValueError("invalid checkpoint tenant id")
    if not settings.database_url:
        yield _memory_saver
        return

    from langgraph.checkpoint.postgres import PostgresSaver
    from psycopg import Connection
    from psycopg.rows import dict_row

    with Connection.connect(
        settings.database_url, autocommit=True, prepare_threshold=0, row_factory=dict_row
    ) as conn:
        # NOINHERIT logins explicitly assume the restricted role. Schema setup
        # belongs to Alembic, never to an application/worker connection.
        conn.execute(
            "SELECT set_config('role', 'contract_agent_runtime', false), "
            "set_config('app.tenant_id', %s, false), "
            "set_config('search_path', 'contract_checkpoints,pg_catalog', false)",
            (tenant_id,),
        )
        row = conn.execute("SELECT max(v) AS v FROM checkpoint_migrations").fetchone()
        if not row or row["v"] != len(PostgresSaver.MIGRATIONS) - 1:
            raise RuntimeError("Checkpoint schema requires an owner migration")
        saver = PostgresSaver(conn, serde=_SERIALIZER)
        yield saver
