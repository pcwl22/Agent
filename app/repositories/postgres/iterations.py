"""Autonomous iteration runs, events and approvals."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from app.repositories.postgres.rows import _json, _maybe_json


class IterationMixin:
    """Autonomous iteration runs, events and approvals."""

    def _create_iteration_run(self, run: dict[str, Any]) -> dict[str, Any]:
        payload = dict(run)
        with self._connect() as conn:
            with conn.cursor() as cur:
                return self._insert_iteration_run_with_cursor(cur, payload)

    def _create_iteration_run_with_event_and_audit(
        self,
        run: dict[str, Any],
        event_type: str,
        event_detail: dict[str, Any],
        audit: dict[str, Any],
    ) -> dict[str, Any]:
        """Atomically create an iteration, its first event, and audit record."""
        payload = dict(run)
        with self._connect() as conn:
            with conn.cursor() as cur:
                created = self._insert_iteration_run_with_cursor(cur, payload)
                self._insert_iteration_event_with_cursor(
                    cur,
                    payload["iteration_id"],
                    event_type,
                    event_detail,
                )
                self._append_audit_record_with_cursor(cur, audit)
                return created

    @staticmethod
    def _insert_iteration_run_with_cursor(
        cur: Any,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        cur.execute(
            """
            INSERT INTO iteration_runs (
                iteration_id, candidate_id, mode, status,
                baseline_revision, target_version_id, proposer_actor, payload,
                created_at, updated_at
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s, %s)
            RETURNING payload
            """,
            (
                payload["iteration_id"],
                payload["candidate_id"],
                payload["mode"],
                payload["status"],
                payload["baseline_revision"],
                payload.get("target_version_id"),
                payload.get("proposer_actor"),
                _json(payload),
                payload["created_at"],
                payload["updated_at"],
            ),
        )
        return _maybe_json(cur.fetchone()[0])

    def _get_iteration_run(self, iteration_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT payload FROM iteration_runs WHERE iteration_id = %s",
                    (iteration_id,),
                )
                row = cur.fetchone()
        return _maybe_json(row[0]) if row else None

    def _list_iteration_runs(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT payload FROM iteration_runs ORDER BY created_at DESC LIMIT %s",
                    (max(1, min(limit, 500)),),
                )
                rows = cur.fetchall()
        return [_maybe_json(row[0]) for row in rows]

    def _delete_iteration_run(
        self,
        iteration_id: str,
        *,
        audit_detail: dict[str, Any] | None = None,
        actor_id: str | None = None,
        credential_id: str | None = None,
    ) -> dict[str, Any] | None:
        """Delete a terminal iteration and its dependent control-plane records."""
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT payload, status
                    FROM iteration_runs
                    WHERE iteration_id = %s
                    FOR UPDATE
                    """,
                    (iteration_id,),
                )
                row = cur.fetchone()
                if row is None:
                    return None
                payload = _maybe_json(row[0])
                status = str(row[1])
                if status in {"pending", "evaluating"}:
                    raise ValueError("运行中的迭代不能删除")
                cur.execute(
                    "SELECT delete_iteration_canary_records(%s)", (iteration_id,)
                )
                cur.execute(
                    "DELETE FROM iteration_approvals WHERE iteration_id = %s",
                    (iteration_id,),
                )
                cur.execute(
                    "DELETE FROM iteration_events WHERE iteration_id = %s",
                    (iteration_id,),
                )
                cur.execute(
                    "DELETE FROM iteration_runs WHERE iteration_id = %s RETURNING payload",
                    (iteration_id,),
                )
                deleted = cur.fetchone()
                if deleted is None:
                    return payload
                self._append_audit_with_cursor(
                    cur,
                    "iteration.delete",
                    "iteration",
                    iteration_id,
                    audit_detail or {},
                    actor_id=actor_id,
                    credential_id=credential_id,
                )
                return _maybe_json(deleted[0])

    def _update_iteration_run_if_status(
        self,
        iteration_id: str,
        expected_status: str,
        updates: dict[str, Any],
    ) -> dict[str, Any] | None:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT payload FROM iteration_runs
                    WHERE iteration_id = %s AND status = %s
                    FOR UPDATE
                    """,
                    (iteration_id, expected_status),
                )
                row = cur.fetchone()
                if row is None:
                    return None
                payload = dict(_maybe_json(row[0]))
                payload.update(updates)
                payload["updated_at"] = datetime.now(timezone.utc).isoformat()
                cur.execute(
                    """
                    UPDATE iteration_runs
                    SET status = %s,
                        target_version_id = %s,
                        payload = %s::jsonb,
                        updated_at = %s
                    WHERE iteration_id = %s AND status = %s
                    RETURNING payload
                    """,
                    (
                        payload["status"],
                        payload.get("target_version_id"),
                        _json(payload),
                        payload["updated_at"],
                        iteration_id,
                        expected_status,
                    ),
                )
                result = cur.fetchone()
                return _maybe_json(result[0]) if result else None

    def _add_iteration_event(
        self,
        iteration_id: str,
        event_type: str,
        detail: dict[str, Any] | None = None,
    ) -> None:
        with self._connect() as conn:
            with conn.cursor() as cur:
                self._insert_iteration_event_with_cursor(
                    cur, iteration_id, event_type, detail or {}
                )

    @staticmethod
    def _insert_iteration_event_with_cursor(
        cur: Any,
        iteration_id: str,
        event_type: str,
        detail: dict[str, Any],
    ) -> None:
        cur.execute(
            """
            INSERT INTO iteration_events (iteration_id, event_type, detail)
            VALUES (%s, %s, %s::jsonb)
            """,
            (iteration_id, event_type, _json(detail)),
        )

    def _list_iteration_events(self, iteration_id: str) -> list[dict[str, Any]]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT id, event_type, detail, created_at
                    FROM iteration_events
                    WHERE iteration_id = %s
                    ORDER BY id ASC
                    """,
                    (iteration_id,),
                )
                rows = cur.fetchall()
        return [
            {
                "id": row[0],
                "event_type": row[1],
                "detail": _maybe_json(row[2]),
                "created_at": row[3].isoformat(),
            }
            for row in rows
        ]

    def _list_iteration_approvals(self, iteration_id: str) -> list[dict[str, Any]]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT actor_id, artifact_sha256, created_at
                    FROM iteration_approvals
                    WHERE iteration_id = %s
                    ORDER BY created_at ASC, actor_id ASC
                    """,
                    (iteration_id,),
                )
                rows = cur.fetchall()
        return [
            {
                "actor_id": row[0],
                "artifact_sha256": row[1],
                "created_at": row[2].isoformat(),
            }
            for row in rows
        ]
