"""PostgreSQL persistence for governed evaluation data."""
from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any


class PostgresEvaluationRepository:
    def __init__(
        self,
        connect: Callable[[], Any],
        append_audit: Callable[..., Any] | None = None,
    ) -> None:
        self._connect = connect
        self._append_audit = append_audit

    def _audit(self, cur: Any, audit: dict[str, Any]) -> None:
        if self._append_audit is None:
            raise RuntimeError("transactional audit writer is not configured")
        self._append_audit(
            cur,
            audit["action"],
            audit["resource_type"],
            audit["resource_id"],
            audit.get("detail") or {},
            actor_id=audit.get("actor_id"),
            credential_id=audit.get("credential_id"),
        )

    def create_real_sample(self, sample: dict[str, Any]) -> dict[str, Any]:
        payload = dict(sample)
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO real_eval_samples (sample_id, payload, created_at, updated_at)
                    VALUES (%s, %s::jsonb, %s, now())
                    ON CONFLICT (sample_id) DO UPDATE SET
                        payload = EXCLUDED.payload,
                        updated_at = now()
                    RETURNING payload
                    """,
                    (payload["sample_id"], _json(payload), payload["created_at"]),
                )
                return _maybe_json(cur.fetchone()[0])

    def create_real_sample_with_audit(
        self,
        sample: dict[str, Any],
        audit: dict[str, Any],
    ) -> dict[str, Any]:
        payload = dict(sample)
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO real_eval_samples (sample_id, payload, created_at, updated_at)
                    VALUES (%s, %s::jsonb, %s, now())
                    ON CONFLICT (sample_id) DO UPDATE SET
                        payload = EXCLUDED.payload,
                        updated_at = now()
                    RETURNING payload
                    """,
                    (payload["sample_id"], _json(payload), payload["created_at"]),
                )
                persisted = _maybe_json(cur.fetchone()[0])
                self._audit(cur, audit)
                return persisted

    def list_real_samples(self) -> list[dict[str, Any]]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT payload FROM real_eval_samples ORDER BY created_at ASC")
                rows = cur.fetchall()
        return [_maybe_json(row[0]) for row in rows]

    def update_real_sample(
        self, sample_id: str, updates: dict[str, Any]
    ) -> dict[str, Any] | None:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT payload FROM real_eval_samples WHERE sample_id = %s FOR UPDATE",
                    (sample_id,),
                )
                row = cur.fetchone()
                if row is None:
                    return None
                payload = dict(_maybe_json(row[0]))
                payload.update(updates)
                cur.execute(
                    """
                    UPDATE real_eval_samples
                    SET payload = %s::jsonb, updated_at = now()
                    WHERE sample_id = %s
                    RETURNING payload
                    """,
                    (_json(payload), sample_id),
                )
                return _maybe_json(cur.fetchone()[0])

    def update_real_sample_if_label_fingerprint(
        self,
        sample_id: str,
        expected_label_fingerprint: str,
        updates: dict[str, Any],
    ) -> dict[str, Any] | None:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT payload
                    FROM real_eval_samples
                    WHERE sample_id = %s
                      AND payload #>> '{label_provenance,label_fingerprint}' = %s
                    FOR UPDATE
                    """,
                    (sample_id, expected_label_fingerprint),
                )
                row = cur.fetchone()
                if row is None:
                    return None
                payload = dict(_maybe_json(row[0]))
                payload.update(updates)
                cur.execute(
                    """
                    UPDATE real_eval_samples
                    SET payload = %s::jsonb, updated_at = now()
                    WHERE sample_id = %s
                      AND payload #>> '{label_provenance,label_fingerprint}' = %s
                    RETURNING payload
                    """,
                    (_json(payload), sample_id, expected_label_fingerprint),
                )
                updated = cur.fetchone()
                return _maybe_json(updated[0]) if updated is not None else None

    def update_real_sample_with_audit(
        self,
        sample_id: str,
        updates: dict[str, Any],
        audit: dict[str, Any],
        *,
        expected_label_fingerprint: str | None = None,
    ) -> dict[str, Any] | None:
        with self._connect() as conn:
            with conn.cursor() as cur:
                if expected_label_fingerprint is None:
                    cur.execute(
                        "SELECT payload FROM real_eval_samples WHERE sample_id = %s FOR UPDATE",
                        (sample_id,),
                    )
                else:
                    cur.execute(
                        """
                        SELECT payload FROM real_eval_samples
                        WHERE sample_id = %s
                          AND payload #>> '{label_provenance,label_fingerprint}' = %s
                        FOR UPDATE
                        """,
                        (sample_id, expected_label_fingerprint),
                    )
                row = cur.fetchone()
                if row is None:
                    return None
                payload = dict(_maybe_json(row[0]))
                payload.update(updates)
                cur.execute(
                    """
                    UPDATE real_eval_samples
                    SET payload = %s::jsonb, updated_at = now()
                    WHERE sample_id = %s
                    RETURNING payload
                    """,
                    (_json(payload), sample_id),
                )
                persisted = _maybe_json(cur.fetchone()[0])
                self._audit(cur, audit)
                return persisted

    def delete_real_sample(self, sample_id: str) -> bool:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM real_eval_samples WHERE sample_id = %s", (sample_id,))
                return bool(cur.rowcount)

    def delete_real_sample_with_audit(
        self,
        sample_id: str,
        audit: dict[str, Any],
    ) -> bool:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM real_eval_samples WHERE sample_id = %s", (sample_id,))
                if not cur.rowcount:
                    return False
                self._audit(cur, audit)
                return True

    def create_rule_candidate(self, candidate: dict[str, Any]) -> dict[str, Any]:
        payload = dict(candidate)
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO rule_candidates (
                        candidate_id, status, created_by, payload, created_at, updated_at
                    ) VALUES (%s, %s, %s, %s::jsonb, %s, now())
                    ON CONFLICT (candidate_id) DO UPDATE SET
                        status = EXCLUDED.status,
                        created_by = COALESCE(EXCLUDED.created_by, rule_candidates.created_by),
                        payload = EXCLUDED.payload,
                        updated_at = now()
                    RETURNING payload
                    """,
                    (
                        payload["candidate_id"],
                        payload.get("status", "open"),
                        payload.get("created_by"),
                        _json(payload),
                        payload["created_at"],
                    ),
                )
                return _maybe_json(cur.fetchone()[0])

    def create_rule_candidate_with_audit(
        self,
        candidate: dict[str, Any],
        audit: dict[str, Any],
    ) -> dict[str, Any]:
        payload = dict(candidate)
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO rule_candidates (
                        candidate_id, status, created_by, payload, created_at, updated_at
                    ) VALUES (%s, %s, %s, %s::jsonb, %s, now())
                    ON CONFLICT (candidate_id) DO UPDATE SET
                        status = EXCLUDED.status,
                        created_by = COALESCE(EXCLUDED.created_by, rule_candidates.created_by),
                        payload = EXCLUDED.payload,
                        updated_at = now()
                    RETURNING payload
                    """,
                    (
                        payload["candidate_id"],
                        payload.get("status", "open"),
                        payload.get("created_by"),
                        _json(payload),
                        payload["created_at"],
                    ),
                )
                persisted = _maybe_json(cur.fetchone()[0])
                self._audit(cur, audit)
                return persisted

    def list_rule_candidates(self, status: str = "all") -> list[dict[str, Any]]:
        sql = "SELECT payload FROM rule_candidates"
        params: tuple[Any, ...] = ()
        if status != "all":
            sql += " WHERE status = %s"
            params = (status,)
        sql += " ORDER BY created_at DESC"
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, params)
                rows = cur.fetchall()
        return [_maybe_json(row[0]) for row in rows]

    def transition_rule_candidate(
        self, candidate_id: str, expected_status: str, new_status: str
    ) -> dict[str, Any] | None:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE rule_candidates
                    SET status = %s,
                        payload = jsonb_set(payload, '{status}', to_jsonb(%s::text), true),
                        updated_at = now()
                    WHERE candidate_id = %s AND status = %s
                    RETURNING payload
                    """,
                    (new_status, new_status, candidate_id, expected_status),
                )
                row = cur.fetchone()
                return _maybe_json(row[0]) if row else None

    def transition_rule_candidate_with_audit(
        self,
        candidate_id: str,
        expected_status: str,
        new_status: str,
        audit: dict[str, Any],
    ) -> dict[str, Any] | None:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE rule_candidates
                    SET status = %s,
                        payload = jsonb_set(payload, '{status}', to_jsonb(%s::text), true),
                        updated_at = now()
                    WHERE candidate_id = %s AND status = %s
                    RETURNING payload
                    """,
                    (new_status, new_status, candidate_id, expected_status),
                )
                row = cur.fetchone()
                if row is None:
                    return None
                persisted = _maybe_json(row[0])
                self._audit(cur, audit)
                return persisted

    def delete_rule_candidate(self, candidate_id: str) -> bool:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM rule_candidates WHERE candidate_id = %s", (candidate_id,))
                return bool(cur.rowcount)

    def record_evaluation_run(self, run: dict[str, Any]) -> None:
        payload = dict(run)
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO evaluation_runs (payload, created_at) VALUES (%s::jsonb, %s)",
                    (_json(payload), payload["created_at"]),
                )

    def record_evaluation_run_with_audit(
        self,
        run: dict[str, Any],
        audit: dict[str, Any],
    ) -> None:
        payload = dict(run)
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO evaluation_runs (payload, created_at) VALUES (%s::jsonb, %s)",
                    (_json(payload), payload["created_at"]),
                )
                self._audit(cur, audit)

    def list_evaluation_runs(self, limit: int = 12) -> list[dict[str, Any]]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT payload FROM evaluation_runs
                    WHERE archived_at IS NULL
                    ORDER BY created_at DESC, id DESC
                    LIMIT %s
                    """,
                    (max(1, min(limit, 100)),),
                )
                rows = cur.fetchall()
        return [_maybe_json(row[0]) for row in rows]

    def reset_evaluation_runs(self) -> None:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute("UPDATE evaluation_runs SET archived_at = now() WHERE archived_at IS NULL")

    def reset_evaluation_runs_with_audit(self, audit: dict[str, Any]) -> None:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute("UPDATE evaluation_runs SET archived_at = now() WHERE archived_at IS NULL")
                self._audit(cur, audit)


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)


def _maybe_json(value: Any) -> Any:
    return json.loads(value) if isinstance(value, str) else value
