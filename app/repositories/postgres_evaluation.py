"""PostgreSQL persistence for governed evaluation data."""
from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

from app.pagination import decode_cursor, encode_cursor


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

    def list_real_samples(
        self,
        *,
        limit: int | None = None,
        offset: int = 0,
        include_holdout: bool = True,
    ) -> list[dict[str, Any]]:
        sql = "SELECT payload FROM real_eval_samples"
        params: list[Any] = []
        if not include_holdout:
            sql += " WHERE COALESCE(payload->>'split', 'quarantine') <> 'holdout'"
        sql += " ORDER BY created_at ASC"
        if limit is not None:
            sql += " LIMIT %s OFFSET %s"
            params.extend((max(1, min(int(limit), 200)), max(0, int(offset))))
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, tuple(params))
                rows = cur.fetchall()
        return [_maybe_json(row[0]) for row in rows]

    def list_real_samples_page(
        self,
        *,
        limit: int,
        cursor: str | None = None,
        include_holdout: bool = True,
    ) -> dict[str, Any]:
        page_limit = max(1, min(int(limit), 200))
        position = decode_cursor(cursor)
        predicates: list[str] = []
        params: list[Any] = []
        if not include_holdout:
            predicates.append("COALESCE(payload->>'split', 'quarantine') <> 'holdout'")
        if position is not None:
            predicates.append("(created_at, sample_id) > (%s::timestamptz, %s)")
            params.extend(position)
        sql = "SELECT payload, created_at, sample_id FROM real_eval_samples"
        if predicates:
            sql += " WHERE " + " AND ".join(predicates)
        sql += " ORDER BY created_at ASC, sample_id ASC LIMIT %s"
        params.append(page_limit + 1)
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, tuple(params))
                rows = cur.fetchall()
        return _page_from_rows(rows, page_limit)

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
        expected_review_perspective: str | None = None,
        expected_split: str | None = None,
        expected_label_status: str | None = None,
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
                provenance = payload.get("label_provenance") or {}
                if (
                    expected_label_fingerprint is not None
                    and provenance.get("label_fingerprint") != expected_label_fingerprint
                ):
                    return None
                if (
                    expected_review_perspective is not None
                    and payload.get("review_perspective", "neutral") != expected_review_perspective
                ):
                    return None
                if expected_split is not None and payload.get("split") != expected_split:
                    return None
                if (
                    expected_label_status is not None
                    and provenance.get("status") != expected_label_status
                ):
                    return None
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
        *,
        expected_label_fingerprint: str | None = None,
        expected_review_perspective: str | None = None,
        expected_split: str | None = None,
        expected_label_status: str | None = None,
    ) -> bool:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT payload FROM real_eval_samples WHERE sample_id = %s FOR UPDATE",
                    (sample_id,),
                )
                row = cur.fetchone()
                if row is None:
                    return False
                payload = dict(_maybe_json(row[0]))
                provenance = payload.get("label_provenance") or {}
                if (
                    expected_label_fingerprint is not None
                    and provenance.get("label_fingerprint") != expected_label_fingerprint
                ):
                    return False
                if (
                    expected_review_perspective is not None
                    and payload.get("review_perspective", "neutral") != expected_review_perspective
                ):
                    return False
                if expected_split is not None and payload.get("split") != expected_split:
                    return False
                if (
                    expected_label_status is not None
                    and provenance.get("status") != expected_label_status
                ):
                    return False
                cur.execute("DELETE FROM real_eval_samples WHERE sample_id = %s", (sample_id,))
                if not cur.rowcount:
                    return False
                self._audit(cur, audit)
                return True

    def create_rule_candidate(self, candidate: dict[str, Any]) -> dict[str, Any]:
        payload = dict(candidate)
        with self._connect() as conn:
            with conn.cursor() as cur:
                persisted, _inserted = self._insert_rule_candidate(cur, payload)
                return persisted

    def create_rule_candidate_with_audit(
        self,
        candidate: dict[str, Any],
        audit: dict[str, Any],
    ) -> dict[str, Any]:
        payload = dict(candidate)
        with self._connect() as conn:
            with conn.cursor() as cur:
                persisted, inserted = self._insert_rule_candidate(cur, payload)
                if inserted:
                    self._audit(cur, audit)
                return persisted

    @staticmethod
    def _insert_rule_candidate(cur: Any, payload: dict[str, Any]) -> tuple[dict[str, Any], bool]:
        cur.execute(
            """
            INSERT INTO rule_candidates (
                candidate_id, status, created_by, payload, created_at, updated_at
            ) VALUES (%s, %s, %s, %s::jsonb, %s, now())
            ON CONFLICT (tenant_id, candidate_id) DO NOTHING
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
        row = cur.fetchone()
        inserted = row is not None
        if row is None:
            cur.execute(
                "SELECT payload FROM rule_candidates WHERE candidate_id = %s",
                (payload["candidate_id"],),
            )
            row = cur.fetchone()
        return _maybe_json(row[0]), inserted

    def list_rule_candidates(
        self,
        status: str = "all",
        *,
        limit: int | None = None,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        sql = "SELECT payload FROM rule_candidates"
        params: tuple[Any, ...] = ()
        if status != "all":
            sql += " WHERE status = %s"
            params = (status,)
        sql += " ORDER BY created_at DESC"
        if limit is not None:
            sql += " LIMIT %s OFFSET %s"
            params += (max(1, min(int(limit), 200)), max(0, int(offset)))
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, params)
                rows = cur.fetchall()
        return [_maybe_json(row[0]) for row in rows]

    def list_rule_candidates_page(
        self,
        status: str = "all",
        *,
        limit: int,
        cursor: str | None = None,
    ) -> dict[str, Any]:
        page_limit = max(1, min(int(limit), 200))
        position = decode_cursor(cursor)
        predicates: list[str] = []
        params: list[Any] = []
        if status != "all":
            predicates.append("status = %s")
            params.append(status)
        if position is not None:
            predicates.append("(created_at, candidate_id) < (%s::timestamptz, %s)")
            params.extend(position)
        sql = "SELECT payload, created_at, candidate_id FROM rule_candidates"
        if predicates:
            sql += " WHERE " + " AND ".join(predicates)
        sql += " ORDER BY created_at DESC, candidate_id DESC LIMIT %s"
        params.append(page_limit + 1)
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, tuple(params))
                rows = cur.fetchall()
        return _page_from_rows(rows, page_limit)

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


def _page_from_rows(rows: list[tuple[Any, ...]], limit: int) -> dict[str, Any]:
    has_more = len(rows) > limit
    visible = rows[:limit]
    next_cursor = None
    if has_more and visible:
        created_at = visible[-1][1]
        created_text = created_at.isoformat() if hasattr(created_at, "isoformat") else str(created_at)
        next_cursor = encode_cursor(created_text, str(visible[-1][2]))
    return {
        "items": [_maybe_json(row[0]) for row in visible],
        "next_cursor": next_cursor,
        "has_more": has_more,
    }
