"""Rule candidates, runtime state, version records and activation."""

from __future__ import annotations

from typing import Any

from app.pagination import decode_cursor, encode_cursor
from app.ports.errors import RuleStateConflict as _RuleStateConflict
from app.repositories.postgres.rows import _canonical_json, _json, _maybe_json
from app.rule_artifacts import verify_rule_version_artifact


class RuleMixin:
    """Rule candidates, runtime state, version records and activation."""

    def _create_rule_candidate(self, candidate: dict[str, Any]) -> dict[str, Any]:
        return self._evaluation_repository.create_rule_candidate(candidate)

    def _create_rule_candidate_with_audit(
        self,
        candidate: dict[str, Any],
        audit: dict[str, Any],
    ) -> dict[str, Any]:
        return self._evaluation_repository.create_rule_candidate_with_audit(
            candidate, audit
        )

    def _list_rule_candidates(
        self,
        status: str = "all",
        *,
        limit: int | None = None,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        return self._evaluation_repository.list_rule_candidates(
            status,
            limit=limit,
            offset=offset,
        )

    def _list_rule_candidates_page(
        self,
        status: str = "all",
        *,
        limit: int,
        cursor: str | None = None,
    ) -> dict[str, Any]:
        return self._evaluation_repository.list_rule_candidates_page(
            status,
            limit=limit,
            cursor=cursor,
        )

    def _transition_rule_candidate(
        self,
        candidate_id: str,
        expected_status: str,
        new_status: str,
    ) -> dict[str, Any] | None:
        return self._evaluation_repository.transition_rule_candidate(
            candidate_id, expected_status, new_status
        )

    def _transition_rule_candidate_with_audit(
        self,
        candidate_id: str,
        expected_status: str,
        new_status: str,
        audit: dict[str, Any],
    ) -> dict[str, Any] | None:
        return self._evaluation_repository.transition_rule_candidate_with_audit(
            candidate_id, expected_status, new_status, audit
        )

    def _delete_rule_candidate(self, candidate_id: str) -> bool:
        return self._evaluation_repository.delete_rule_candidate(candidate_id)

    def _get_rule_runtime_revision(self, scope: str = "default") -> int | None:
        """轻量读取当前规则 revision,供热路径在版本未变时短路全量同步。"""
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT revision FROM rule_runtime_state WHERE scope = %s",
                    (scope,),
                )
                row = cur.fetchone()
        return int(row[0]) if row else None

    def _get_rule_runtime_state(self, scope: str = "default") -> dict[str, Any] | None:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT revision, payload, active_version_id FROM rule_runtime_state WHERE scope = %s",
                    (scope,),
                )
                row = cur.fetchone()
        if row is None:
            return None
        payload = dict(_maybe_json(row[1]))
        payload["revision"] = int(row[0])
        payload["active_version_id"] = row[2]
        return payload

    def _save_rule_runtime_state(
        self,
        snapshot: dict[str, Any],
        *,
        expected_revision: int,
        active_version_id: str | None = None,
        scope: str = "default",
    ) -> dict[str, Any] | None:
        payload = dict(snapshot)
        with self._connect() as conn:
            with conn.cursor() as cur:
                if expected_revision == 0:
                    cur.execute(
                        """
                        INSERT INTO rule_runtime_state (
                            scope, revision, payload, active_version_id, updated_at
                        ) VALUES (%s, 1, %s::jsonb, %s, now())
                        ON CONFLICT (tenant_id, scope) DO NOTHING
                        RETURNING revision
                        """,
                        (scope, _json(payload), active_version_id),
                    )
                else:
                    cur.execute(
                        """
                        UPDATE rule_runtime_state
                        SET revision = revision + 1,
                            payload = %s::jsonb,
                            active_version_id = %s,
                            updated_at = now()
                        WHERE scope = %s AND revision = %s
                        RETURNING revision
                        """,
                        (_json(payload), active_version_id, scope, expected_revision),
                    )
                row = cur.fetchone()
        if row is None:
            return None
        payload["revision"] = int(row[0])
        payload["active_version_id"] = active_version_id
        return payload

    def _save_rule_runtime_state_with_audit(
        self,
        snapshot: dict[str, Any],
        *,
        expected_revision: int,
        audit_action: str,
        audit_resource_type: str,
        audit_resource_id: str,
        audit_detail: dict[str, Any] | None = None,
        actor_id: str | None = None,
        credential_id: str | None = None,
        request_id: str | None = None,
        request_method: str | None = None,
        request_path: str | None = None,
        active_version_id: str | None = None,
        scope: str = "default",
    ) -> dict[str, Any] | None:
        """CAS-update shared rules and append compliance audit in one transaction."""
        payload = dict(snapshot)
        try:
            with self._connect() as conn:
                with conn.cursor() as cur:
                    if expected_revision == 0:
                        cur.execute(
                            """
                            INSERT INTO rule_runtime_state (
                                scope, revision, payload, active_version_id, updated_at
                            ) VALUES (%s, 1, %s::jsonb, %s, now())
                            ON CONFLICT (tenant_id, scope) DO NOTHING
                            RETURNING revision
                            """,
                            (scope, _json(payload), active_version_id),
                        )
                    else:
                        cur.execute(
                            """
                            UPDATE rule_runtime_state
                            SET revision = revision + 1,
                                payload = %s::jsonb,
                                active_version_id = %s,
                                updated_at = now()
                            WHERE scope = %s AND revision = %s
                            RETURNING revision
                            """,
                            (
                                _json(payload),
                                active_version_id,
                                scope,
                                expected_revision,
                            ),
                        )
                    row = cur.fetchone()
                    if row is None:
                        raise _RuleStateConflict()
                    self._append_audit_with_cursor(
                        cur,
                        audit_action,
                        audit_resource_type,
                        audit_resource_id,
                        audit_detail or {},
                        actor_id=actor_id,
                        credential_id=credential_id,
                        request_id=request_id,
                        request_method=request_method,
                        request_path=request_path,
                    )
                    revision = int(row[0])
        except _RuleStateConflict:
            return None
        payload["revision"] = revision
        payload["active_version_id"] = active_version_id
        return payload

    def _save_rule_version_record(
        self,
        version_id: str,
        payload: dict[str, Any],
        *,
        parent_version_id: str | None = None,
    ) -> None:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO rule_versions (
                        version_id, payload, created_at, parent_version_id
                    ) VALUES (%s, %s::jsonb, %s, %s)
                    ON CONFLICT (version_id) DO NOTHING
                    """,
                    (
                        version_id,
                        _json(payload),
                        payload["created_at"],
                        parent_version_id,
                    ),
                )

    def _get_rule_version_record(self, version_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT payload FROM rule_versions WHERE version_id = %s",
                    (version_id,),
                )
                row = cur.fetchone()
        return _maybe_json(row[0]) if row else None

    @staticmethod
    def _insert_rule_version_idempotently(
        cur: Any,
        version: dict[str, Any],
    ) -> None:
        """Insert once; an existing ID is valid only for identical payload content."""
        version_id = str(version["version_id"])
        cur.execute(
            """
            INSERT INTO rule_versions (
                version_id, payload, created_at, parent_version_id
            ) VALUES (%s, %s::jsonb, %s, %s)
            ON CONFLICT (version_id) DO NOTHING
            RETURNING version_id
            """,
            (
                version_id,
                _json(version),
                version["created_at"],
                version.get("parent_version_id"),
            ),
        )
        if cur.fetchone() is not None:
            return
        cur.execute(
            "SELECT payload FROM rule_versions WHERE version_id = %s",
            (version_id,),
        )
        existing = cur.fetchone()
        if existing is None or _canonical_json(
            _maybe_json(existing[0])
        ) != _canonical_json(version):
            raise _RuleStateConflict()

    def _list_rule_version_records(
        self,
        *,
        limit: int | None = None,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        active = self._get_rule_runtime_state()
        active_version_id = active.get("active_version_id") if active else None
        with self._connect() as conn:
            with conn.cursor() as cur:
                sql = "SELECT payload FROM rule_versions ORDER BY created_at DESC"
                params: tuple[Any, ...] = ()
                if limit is not None:
                    sql += " LIMIT %s OFFSET %s"
                    params = (max(1, min(int(limit), 200)), max(0, int(offset)))
                cur.execute(sql, params)
                rows = cur.fetchall()
        versions = []
        for row in rows:
            payload = dict(_maybe_json(row[0]))
            payload["is_active"] = payload.get("version_id") == active_version_id
            versions.append(payload)
        return versions

    def _list_rule_version_records_page(
        self,
        *,
        limit: int,
        cursor: str | None = None,
    ) -> dict[str, Any]:
        page_limit = max(1, min(int(limit), 200))
        position = decode_cursor(cursor)
        active = self._get_rule_runtime_state()
        active_version_id = active.get("active_version_id") if active else None
        sql = "SELECT payload, created_at, version_id FROM rule_versions"
        params: list[Any] = []
        if position is not None:
            sql += " WHERE (created_at, version_id) < (%s::timestamptz, %s)"
            params.extend(position)
        sql += " ORDER BY created_at DESC, version_id DESC LIMIT %s"
        params.append(page_limit + 1)
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, tuple(params))
                rows = cur.fetchall()
        has_more = len(rows) > page_limit
        visible = rows[:page_limit]
        items: list[dict[str, Any]] = []
        for row in visible:
            payload = dict(_maybe_json(row[0]))
            payload["is_active"] = payload.get("version_id") == active_version_id
            items.append(payload)
        next_cursor = None
        if has_more and visible:
            created_at = visible[-1][1]
            created_text = (
                created_at.isoformat()
                if hasattr(created_at, "isoformat")
                else str(created_at)
            )
            next_cursor = encode_cursor(created_text, str(visible[-1][2]))
        return {"items": items, "next_cursor": next_cursor, "has_more": has_more}

    def _save_rule_version_and_activate(
        self,
        version: dict[str, Any],
        snapshot: dict[str, Any],
        *,
        expected_revision: int,
        scope: str = "default",
    ) -> dict[str, Any] | None:
        version_id = str(version["version_id"])
        try:
            with self._connect() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        INSERT INTO rule_versions (
                            version_id, payload, created_at, parent_version_id
                        ) VALUES (%s, %s::jsonb, %s, %s)
                        ON CONFLICT (version_id) DO NOTHING
                        """,
                        (
                            version_id,
                            _json(version),
                            version["created_at"],
                            version.get("parent_version_id"),
                        ),
                    )
                    if expected_revision == 0:
                        cur.execute(
                            """
                            INSERT INTO rule_runtime_state (
                                scope, revision, payload, active_version_id, updated_at
                            ) VALUES (%s, 1, %s::jsonb, %s, now())
                            ON CONFLICT (tenant_id, scope) DO NOTHING
                            RETURNING revision
                            """,
                            (scope, _json(snapshot), version_id),
                        )
                    else:
                        cur.execute(
                            """
                            UPDATE rule_runtime_state
                            SET revision = revision + 1,
                                payload = %s::jsonb,
                                active_version_id = %s,
                                updated_at = now()
                            WHERE scope = %s AND revision = %s
                            RETURNING revision
                            """,
                            (_json(snapshot), version_id, scope, expected_revision),
                        )
                    row = cur.fetchone()
                    if row is None:
                        raise _RuleStateConflict()
                    return {
                        "revision": int(row[0]),
                        "active_version_id": version_id,
                    }
        except _RuleStateConflict:
            return None

    def _save_rule_version_and_activate_with_audit(
        self,
        version: dict[str, Any],
        snapshot: dict[str, Any],
        *,
        expected_revision: int,
        audit_action: str,
        audit_resource_type: str,
        audit_resource_id: str,
        audit_detail: dict[str, Any] | None = None,
        actor_id: str | None = None,
        credential_id: str | None = None,
        request_id: str | None = None,
        request_method: str | None = None,
        request_path: str | None = None,
        scope: str = "default",
    ) -> dict[str, Any] | None:
        """Persist a verified version, activate it, and audit in one transaction."""
        version_id = str(version["version_id"])
        verify_rule_version_artifact(version, snapshot)
        try:
            with self._connect() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        INSERT INTO rule_versions (
                            version_id, payload, created_at, parent_version_id
                        ) VALUES (%s, %s::jsonb, %s, %s)
                        ON CONFLICT (version_id) DO NOTHING
                        """,
                        (
                            version_id,
                            _json(version),
                            version["created_at"],
                            version.get("parent_version_id"),
                        ),
                    )
                    if expected_revision == 0:
                        cur.execute(
                            """
                            INSERT INTO rule_runtime_state (
                                scope, revision, payload, active_version_id, updated_at
                            ) VALUES (%s, 1, %s::jsonb, %s, now())
                            ON CONFLICT (tenant_id, scope) DO NOTHING
                            RETURNING revision
                            """,
                            (scope, _json(snapshot), version_id),
                        )
                    else:
                        cur.execute(
                            """
                            UPDATE rule_runtime_state
                            SET revision = revision + 1,
                                payload = %s::jsonb,
                                active_version_id = %s,
                                updated_at = now()
                            WHERE scope = %s AND revision = %s
                            RETURNING revision
                            """,
                            (_json(snapshot), version_id, scope, expected_revision),
                        )
                    row = cur.fetchone()
                    if row is None:
                        raise _RuleStateConflict()
                    self._append_audit_with_cursor(
                        cur,
                        audit_action,
                        audit_resource_type,
                        audit_resource_id,
                        audit_detail or {},
                        actor_id=actor_id,
                        credential_id=credential_id,
                        request_id=request_id,
                        request_method=request_method,
                        request_path=request_path,
                    )
                    return {
                        "revision": int(row[0]),
                        "active_version_id": version_id,
                    }
        except _RuleStateConflict:
            return None

    def _delete_rule_version_record(
        self, version_id: str, scope: str = "default"
    ) -> bool:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT active_version_id FROM rule_runtime_state WHERE scope = %s",
                    (scope,),
                )
                row = cur.fetchone()
                if row and row[0] == version_id:
                    return False
                cur.execute(
                    "DELETE FROM rule_versions WHERE version_id = %s", (version_id,)
                )
                return bool(cur.rowcount)

    def _delete_rule_version_record_with_audit(
        self,
        version_id: str,
        *,
        audit_action: str,
        audit_resource_type: str,
        audit_resource_id: str,
        audit_detail: dict[str, Any] | None = None,
        actor_id: str | None = None,
        credential_id: str | None = None,
        request_id: str | None = None,
        request_method: str | None = None,
        request_path: str | None = None,
        scope: str = "default",
    ) -> bool:
        """Delete a non-active rule version and append its audit atomically."""
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT version_id FROM rule_versions WHERE version_id = %s FOR UPDATE",
                    (version_id,),
                )
                if cur.fetchone() is None:
                    return False
                cur.execute(
                    "SELECT active_version_id FROM rule_runtime_state WHERE scope = %s FOR UPDATE",
                    (scope,),
                )
                row = cur.fetchone()
                if row and row[0] == version_id:
                    return False
                cur.execute(
                    "DELETE FROM rule_versions WHERE version_id = %s RETURNING version_id",
                    (version_id,),
                )
                if cur.fetchone() is None:  # guarded by the locked lookup above
                    raise _RuleStateConflict()
                self._append_audit_with_cursor(
                    cur,
                    audit_action,
                    audit_resource_type,
                    audit_resource_id,
                    audit_detail or {},
                    actor_id=actor_id,
                    credential_id=credential_id,
                    request_id=request_id,
                    request_method=request_method,
                    request_path=request_path,
                )
                return True

    def _rollback_rule_runtime_with_audit(
        self,
        version_id: str,
        *,
        expected_revision: int,
        audit_action: str,
        audit_resource_type: str,
        audit_resource_id: str,
        audit_detail: dict[str, Any] | None = None,
        actor_id: str | None = None,
        credential_id: str | None = None,
        request_id: str | None = None,
        request_method: str | None = None,
        request_path: str | None = None,
        scope: str = "default",
    ) -> dict[str, Any] | None:
        """Verify and activate an existing version with compliance audit atomically."""
        try:
            with self._connect() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        "SELECT payload FROM rule_versions WHERE version_id = %s FOR SHARE",
                        (version_id,),
                    )
                    version_row = cur.fetchone()
                    if version_row is None:
                        raise _RuleStateConflict()
                    version = dict(_maybe_json(version_row[0]))
                    snapshot = version.get("snapshot")
                    if not isinstance(snapshot, dict):
                        verify_rule_version_artifact(version, {})
                        raise _RuleStateConflict()
                    verify_rule_version_artifact(version, snapshot)
                    cur.execute(
                        """
                        UPDATE rule_runtime_state
                        SET revision = revision + 1,
                            payload = %s::jsonb,
                            active_version_id = %s,
                            updated_at = now()
                        WHERE scope = %s AND revision = %s
                        RETURNING revision
                        """,
                        (_json(snapshot), version_id, scope, expected_revision),
                    )
                    state_row = cur.fetchone()
                    if state_row is None:
                        raise _RuleStateConflict()
                    self._append_audit_with_cursor(
                        cur,
                        audit_action,
                        audit_resource_type,
                        audit_resource_id,
                        audit_detail or {},
                        actor_id=actor_id,
                        credential_id=credential_id,
                        request_id=request_id,
                        request_method=request_method,
                        request_path=request_path,
                    )
                    return {
                        "revision": int(state_row[0]),
                        "active_version_id": version_id,
                        "snapshot": snapshot,
                    }
        except _RuleStateConflict:
            return None

    def _accept_rule_candidate_and_activate(
        self,
        candidate_id: str,
        version: dict[str, Any],
        snapshot: dict[str, Any],
        *,
        expected_revision: int,
        scope: str = "default",
    ) -> dict[str, Any] | None:
        version_id = str(version["version_id"])
        try:
            with self._connect() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        UPDATE rule_candidates
                        SET status = 'accepted',
                            payload = jsonb_set(payload, '{status}', '"accepted"'::jsonb, true),
                            updated_at = now()
                        WHERE candidate_id = %s AND status = 'open'
                        RETURNING payload
                        """,
                        (candidate_id,),
                    )
                    candidate_row = cur.fetchone()
                    if candidate_row is None:
                        raise _RuleStateConflict()
                    cur.execute(
                        """
                        INSERT INTO rule_versions (
                            version_id, payload, created_at, parent_version_id
                        ) VALUES (%s, %s::jsonb, %s, %s)
                        ON CONFLICT (version_id) DO NOTHING
                        """,
                        (
                            version_id,
                            _json(version),
                            version["created_at"],
                            version.get("parent_version_id"),
                        ),
                    )
                    if expected_revision == 0:
                        cur.execute(
                            """
                            INSERT INTO rule_runtime_state (
                                scope, revision, payload, active_version_id, updated_at
                            ) VALUES (%s, 1, %s::jsonb, %s, now())
                            ON CONFLICT (tenant_id, scope) DO NOTHING
                            RETURNING revision
                            """,
                            (scope, _json(snapshot), version_id),
                        )
                    else:
                        cur.execute(
                            """
                            UPDATE rule_runtime_state
                            SET revision = revision + 1,
                                payload = %s::jsonb,
                                active_version_id = %s,
                                updated_at = now()
                            WHERE scope = %s AND revision = %s
                            RETURNING revision
                            """,
                            (_json(snapshot), version_id, scope, expected_revision),
                        )
                    state_row = cur.fetchone()
                    if state_row is None:
                        raise _RuleStateConflict()
                    return {
                        "candidate": _maybe_json(candidate_row[0]),
                        "revision": int(state_row[0]),
                        "active_version_id": version_id,
                    }
        except _RuleStateConflict:
            return None
