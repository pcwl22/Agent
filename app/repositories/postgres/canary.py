"""Canary deployments, shadow observations and iteration promotion/rollback."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from app.ports.errors import RuleStateConflict as _RuleStateConflict
from app.repositories.postgres.rows import (
    _canonical_json,
    _json,
    _maybe_json,
    _payload_sha256,
)
from app.rule_artifacts import verify_rule_version_artifact
from app.services.exceptions import ConflictError


class CanaryMixin:
    """Canary deployments, shadow observations and iteration promotion/rollback."""

    def _create_canary_deployment(self, deployment: dict[str, Any]) -> dict[str, Any]:
        payload = dict(deployment)
        try:
            with self._connect() as conn:
                with conn.cursor() as cur:
                    return self._insert_canary_deployment_with_cursor(cur, payload)
        except Exception as exc:
            if getattr(exc, "sqlstate", None) == "23505":
                raise ConflictError("该迭代已有活动 Canary") from exc
            raise

    def _create_canary_deployment_with_event_and_audit(
        self,
        deployment: dict[str, Any],
        event_type: str,
        event_detail: dict[str, Any],
        audit: dict[str, Any],
    ) -> dict[str, Any]:
        """Create a Canary, its timeline event, and compliance audit atomically."""
        payload = dict(deployment)
        try:
            with self._connect() as conn:
                with conn.cursor() as cur:
                    created = self._insert_canary_deployment_with_cursor(cur, payload)
                    cur.execute(
                        """
                        INSERT INTO iteration_events (iteration_id, event_type, detail)
                        VALUES (%s, %s, %s::jsonb)
                        """,
                        (payload["iteration_id"], event_type, _json(event_detail)),
                    )
                    self._append_audit_record_with_cursor(cur, audit)
                    return created
        except Exception as exc:
            if getattr(exc, "sqlstate", None) == "23505":
                raise ConflictError("该迭代已有活动 Canary") from exc
            raise

    @staticmethod
    def _insert_canary_deployment_with_cursor(
        cur: Any,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        cur.execute(
            """
            INSERT INTO deployments (
                deployment_id, iteration_id, deployment_type, status,
                traffic_percent, min_observations, max_regression_rate,
                max_latency_increase_ms, observation_count,
                regression_count, failure_count, payload,
                created_at, updated_at
            ) VALUES (
                %s, %s, 'observation_canary', %s,
                %s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s, %s
            )
            RETURNING payload
            """,
            (
                payload["deployment_id"],
                payload["iteration_id"],
                payload["status"],
                payload["traffic_percent"],
                payload["min_observations"],
                payload["max_regression_rate"],
                payload["max_latency_increase_ms"],
                payload.get("observation_count", 0),
                payload.get("regression_count", 0),
                payload.get("failure_count", 0),
                _json(payload),
                payload["created_at"],
                payload["updated_at"],
            ),
        )
        return _maybe_json(cur.fetchone()[0])

    def _get_canary_deployment(self, deployment_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT payload FROM deployments WHERE deployment_id = %s",
                    (deployment_id,),
                )
                row = cur.fetchone()
        return _maybe_json(row[0]) if row else None

    def _list_canary_deployments(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT payload FROM deployments ORDER BY created_at DESC LIMIT %s",
                    (max(1, min(int(limit), 500)),),
                )
                rows = cur.fetchall()
        return [_maybe_json(row[0]) for row in rows]

    def _list_active_canary_deployments(self) -> list[dict[str, Any]]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT payload FROM deployments
                    WHERE status IN ('observing', 'ready')
                    ORDER BY created_at ASC
                    """
                )
                rows = cur.fetchall()
        return [_maybe_json(row[0]) for row in rows]

    def _list_shadow_observations(
        self,
        deployment_id: str,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT report_id, routing_key_hash,
                           baseline_finding_count, candidate_finding_count,
                           added_findings, removed_findings,
                           baseline_latency_ms, candidate_latency_ms,
                           latency_delta_ms, regression, error_code,
                           detail, created_at
                    FROM shadow_observations
                    WHERE deployment_id = %s
                    ORDER BY created_at DESC, id DESC
                    LIMIT %s
                    """,
                    (deployment_id, max(1, min(int(limit), 500))),
                )
                rows = cur.fetchall()
        return [
            {
                "report_id": row[0],
                "routing_key_hash": row[1],
                "baseline_finding_count": row[2],
                "candidate_finding_count": row[3],
                "added_findings": _maybe_json(row[4]),
                "removed_findings": _maybe_json(row[5]),
                "baseline_latency_ms": row[6],
                "candidate_latency_ms": row[7],
                "latency_delta_ms": row[8],
                "regression": bool(row[9]),
                "error_code": row[10],
                "detail": _maybe_json(row[11]),
                "created_at": row[12].isoformat(),
            }
            for row in rows
        ]

    def _record_shadow_observation(
        self,
        deployment_id: str,
        observation: dict[str, Any],
    ) -> dict[str, Any] | None:
        payload = dict(observation)
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT iteration_id, status, min_observations,
                           max_regression_rate, observation_count,
                           regression_count, failure_count, payload
                    FROM deployments
                    WHERE deployment_id = %s
                      AND status IN ('observing', 'ready')
                    FOR UPDATE
                    """,
                    (deployment_id,),
                )
                deployment_row = cur.fetchone()
                if deployment_row is None:
                    return None
                deployment = dict(_maybe_json(deployment_row[7]))
                cur.execute(
                    """
                    INSERT INTO shadow_observations (
                        deployment_id, report_id, routing_key_hash,
                        baseline_finding_count, candidate_finding_count,
                        added_findings, removed_findings,
                        baseline_latency_ms, candidate_latency_ms,
                        latency_delta_ms, regression, error_code, detail
                    ) VALUES (
                        %s, %s, %s, %s, %s, %s::jsonb, %s::jsonb,
                        %s, %s, %s, %s, %s, %s::jsonb
                    )
                    ON CONFLICT (tenant_id, deployment_id, routing_key_hash)
                    DO NOTHING
                    RETURNING id, created_at
                    """,
                    (
                        deployment_id,
                        payload["report_id"],
                        payload["routing_key_hash"],
                        payload.get("baseline_finding_count", 0),
                        payload.get("candidate_finding_count", 0),
                        _json(payload.get("added_findings", [])),
                        _json(payload.get("removed_findings", [])),
                        payload.get("baseline_latency_ms"),
                        payload.get("candidate_latency_ms", 0.0),
                        payload.get("latency_delta_ms"),
                        bool(payload.get("regression")),
                        payload.get("error_code"),
                        _json(payload.get("detail", {})),
                    ),
                )
                inserted = cur.fetchone()
                if inserted is None:
                    return {"recorded": False, "deployment": deployment}

                observation_count = int(deployment_row[4]) + 1
                regression_count = int(deployment_row[5]) + int(
                    bool(payload.get("regression"))
                )
                failure_count = int(deployment_row[6]) + int(
                    bool(payload.get("error_code"))
                )
                regression_rate = regression_count / observation_count
                previous_status = str(deployment_row[1])
                if observation_count < int(deployment_row[2]):
                    status = "observing"
                elif regression_rate > float(deployment_row[3]):
                    status = "rollback_recommended"
                else:
                    status = "ready"
                updated_at = datetime.now(timezone.utc).isoformat()
                deployment.update(
                    {
                        "status": status,
                        "observation_count": observation_count,
                        "regression_count": regression_count,
                        "failure_count": failure_count,
                        "regression_rate": regression_rate,
                        "updated_at": updated_at,
                    }
                )
                cur.execute(
                    """
                    UPDATE deployments
                    SET status = %s,
                        observation_count = %s,
                        regression_count = %s,
                        failure_count = %s,
                        payload = %s::jsonb,
                        updated_at = %s
                    WHERE deployment_id = %s
                    RETURNING payload
                    """,
                    (
                        status,
                        observation_count,
                        regression_count,
                        failure_count,
                        _json(deployment),
                        updated_at,
                        deployment_id,
                    ),
                )
                updated = _maybe_json(cur.fetchone()[0])
                if (
                    status == "rollback_recommended"
                    and previous_status != "rollback_recommended"
                ):
                    cur.execute(
                        """
                        INSERT INTO iteration_events (iteration_id, event_type, detail)
                        VALUES (
                            %s,
                            'iteration.canary.rollback_recommended',
                            %s::jsonb
                        )
                        """,
                        (
                            deployment_row[0],
                            _json(
                                {
                                    "deployment_id": deployment_id,
                                    "observation_count": observation_count,
                                    "regression_count": regression_count,
                                    "regression_rate": regression_rate,
                                    "threshold": float(deployment_row[3]),
                                }
                            ),
                        ),
                    )
                payload["created_at"] = inserted[1].isoformat()
                return {
                    "recorded": True,
                    "deployment": updated,
                    "observation": payload,
                }

    def _get_iteration_canary_gate(self, iteration_id: str) -> dict[str, Any]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT status FROM deployments "
                    "WHERE iteration_id = %s "
                    "ORDER BY created_at DESC LIMIT 1",
                    (iteration_id,),
                )
                statuses = [str(row[0]) for row in cur.fetchall()]
        return {
            "has_canary": bool(statuses),
            "passed": bool(statuses) and all(status == "ready" for status in statuses),
            "statuses": statuses,
        }

    def _promote_iteration_and_candidate(
        self,
        iteration_id: str,
        *,
        expected_status: str,
        candidate_id: str,
        version: dict[str, Any],
        snapshot: dict[str, Any],
        expected_revision: int,
        actor: str,
        artifact_sha256: str,
        credential_id: str | None = None,
        audit_detail: dict[str, Any] | None = None,
        scope: str = "default",
    ) -> dict[str, Any] | None:
        version_id = str(version["version_id"])
        try:
            with self._connect() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        SELECT payload, proposer_actor FROM iteration_runs
                        WHERE iteration_id = %s AND status = %s
                        FOR UPDATE
                        """,
                        (iteration_id, expected_status),
                    )
                    iteration_row = cur.fetchone()
                    if iteration_row is None:
                        raise _RuleStateConflict()
                    iteration = dict(_maybe_json(iteration_row[0]))
                    if str(iteration.get("candidate_id") or "") != str(candidate_id):
                        raise _RuleStateConflict()
                    evaluated_sha256 = str(
                        dict(iteration.get("result") or {}).get("artifact_sha256") or ""
                    )
                    if not evaluated_sha256 or evaluated_sha256 != artifact_sha256:
                        raise _RuleStateConflict()
                    evaluated_snapshot = dict(
                        dict(iteration.get("artifacts") or {}).get("candidate_snapshot")
                        or {}
                    )
                    if (
                        not evaluated_snapshot
                        or _payload_sha256(evaluated_snapshot) != artifact_sha256
                    ):
                        raise _RuleStateConflict()
                    evaluation_artifact = dict(
                        dict(iteration.get("artifacts") or {}).get(
                            "evaluation_artifact"
                        )
                        or {}
                    )
                    evaluation_artifact_sha256 = str(
                        dict(iteration.get("result") or {}).get(
                            "evaluation_artifact_sha256"
                        )
                        or ""
                    )
                    if (
                        not evaluation_artifact
                        or not evaluation_artifact_sha256
                        or _payload_sha256(evaluation_artifact)
                        != evaluation_artifact_sha256
                    ):
                        raise _RuleStateConflict()
                    if int(iteration.get("baseline_revision", -1)) != int(
                        expected_revision
                    ):
                        raise _RuleStateConflict()
                    if int(version.get("base_revision", -1)) != int(expected_revision):
                        raise _RuleStateConflict()
                    if str(version.get("iteration_id") or "") != iteration_id:
                        raise _RuleStateConflict()
                    if version.get("parent_version_id") != iteration.get(
                        "baseline_version_id"
                    ):
                        raise _RuleStateConflict()
                    if (
                        version.get("evaluation_artifact_sha256")
                        != evaluation_artifact_sha256
                    ):
                        raise _RuleStateConflict()
                    expected_promoted_snapshot = dict(evaluated_snapshot)
                    expected_promoted_snapshot["version"] = version_id
                    if _canonical_json(snapshot) != _canonical_json(
                        expected_promoted_snapshot
                    ):
                        raise _RuleStateConflict()
                    if _canonical_json(version.get("snapshot")) != _canonical_json(
                        snapshot
                    ):
                        raise _RuleStateConflict()
                    artifact_identity = verify_rule_version_artifact(version, snapshot)
                    cur.execute(
                        """
                        SELECT payload, created_by FROM rule_candidates
                        WHERE candidate_id = %s AND status = 'open'
                        FOR UPDATE
                        """,
                        (candidate_id,),
                    )
                    candidate_locked = cur.fetchone()
                    if candidate_locked is None:
                        raise _RuleStateConflict()
                    candidate_payload = dict(_maybe_json(candidate_locked[0]))
                    proposer_actor = (
                        iteration_row[1]
                        or iteration.get("proposer_actor")
                        or candidate_locked[1]
                        or candidate_payload.get("created_by")
                    )
                    if proposer_actor and str(proposer_actor) == actor:
                        raise _RuleStateConflict()
                    cur.execute(
                        """
                        INSERT INTO iteration_approvals (
                            iteration_id, actor_id, artifact_sha256
                        ) VALUES (%s, %s, %s)
                        ON CONFLICT (iteration_id, actor_id, artifact_sha256) DO NOTHING
                        """,
                        (iteration_id, actor, artifact_sha256),
                    )
                    cur.execute(
                        """
                        SELECT 1 FROM iteration_approvals
                        WHERE iteration_id = %s
                          AND artifact_sha256 = %s
                          AND actor_id <> COALESCE(%s::text, '')
                        LIMIT 1
                        """,
                        (iteration_id, artifact_sha256, proposer_actor),
                    )
                    if cur.fetchone() is None:
                        raise _RuleStateConflict()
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
                    self._insert_rule_version_idempotently(cur, version)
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
                    promoted_at = datetime.now(timezone.utc).isoformat()
                    iteration.update(
                        {
                            "status": "promoted",
                            "target_version_id": version_id,
                            "approved_by": actor,
                            "promoted_at": promoted_at,
                            "updated_at": promoted_at,
                            "artifact_manifest_sha256": artifact_identity[
                                "manifest_sha256"
                            ],
                            "artifact_signature_status": artifact_identity["status"],
                            "artifact_key_id": artifact_identity["key_id"],
                        }
                    )
                    cur.execute(
                        """
                        UPDATE iteration_runs
                        SET status = 'promoted',
                            target_version_id = %s,
                            payload = %s::jsonb,
                            updated_at = %s
                        WHERE iteration_id = %s AND status = %s
                        RETURNING payload
                        """,
                        (
                            version_id,
                            _json(iteration),
                            promoted_at,
                            iteration_id,
                            expected_status,
                        ),
                    )
                    updated_iteration = cur.fetchone()
                    if updated_iteration is None:
                        raise _RuleStateConflict()
                    cur.execute(
                        """
                        INSERT INTO iteration_events (iteration_id, event_type, detail)
                        VALUES (%s, 'iteration.promoted', %s::jsonb)
                        """,
                        (
                            iteration_id,
                            _json(
                                {
                                    "actor": actor,
                                    "version_id": version_id,
                                    "runtime_revision": int(state_row[0]),
                                    "artifact_manifest_sha256": artifact_identity[
                                        "manifest_sha256"
                                    ],
                                }
                            ),
                        ),
                    )
                    compliance_detail = dict(audit_detail or {})
                    compliance_detail.update(
                        {
                            "candidate_id": candidate_id,
                            "status": "promoted",
                            "target_version_id": version_id,
                            "artifact_sha256": artifact_sha256,
                            "artifact_manifest_sha256": artifact_identity[
                                "manifest_sha256"
                            ],
                            "artifact_signature_status": artifact_identity["status"],
                            "artifact_key_id": artifact_identity["key_id"],
                            "runtime_revision": int(state_row[0]),
                        }
                    )
                    self._append_audit_with_cursor(
                        cur,
                        "iteration.approve",
                        "iteration",
                        iteration_id,
                        compliance_detail,
                        actor_id=actor,
                        credential_id=credential_id,
                    )
                    return {
                        "iteration": _maybe_json(updated_iteration[0]),
                        "candidate": _maybe_json(candidate_row[0]),
                        "revision": int(state_row[0]),
                    }
        except _RuleStateConflict:
            return None

    def _rollback_iteration_run(
        self,
        iteration_id: str,
        *,
        version: dict[str, Any],
        snapshot: dict[str, Any],
        expected_revision: int,
        actor: str,
        reason: str,
        credential_id: str | None = None,
        audit_detail: dict[str, Any] | None = None,
        scope: str = "default",
    ) -> dict[str, Any] | None:
        version_id = str(version["version_id"])
        try:
            with self._connect() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        SELECT payload FROM iteration_runs
                        WHERE iteration_id = %s AND status = 'promoted'
                        FOR UPDATE
                        """,
                        (iteration_id,),
                    )
                    iteration_row = cur.fetchone()
                    if iteration_row is None:
                        raise _RuleStateConflict()
                    iteration = dict(_maybe_json(iteration_row[0]))
                    target_version_id = str(iteration.get("target_version_id") or "")
                    if not target_version_id:
                        raise _RuleStateConflict()
                    baseline_snapshot = dict(
                        dict(iteration.get("artifacts") or {}).get("baseline_snapshot")
                        or {}
                    )
                    expected_rollback_snapshot = dict(baseline_snapshot)
                    expected_rollback_snapshot["version"] = version_id
                    if (
                        not baseline_snapshot
                        or _canonical_json(snapshot)
                        != _canonical_json(expected_rollback_snapshot)
                        or _canonical_json(version.get("snapshot"))
                        != _canonical_json(snapshot)
                    ):
                        raise _RuleStateConflict()
                    if int(version.get("base_revision", -1)) != int(expected_revision):
                        raise _RuleStateConflict()
                    if str(version.get("iteration_id") or "") != iteration_id:
                        raise _RuleStateConflict()
                    if str(version.get("parent_version_id") or "") != target_version_id:
                        raise _RuleStateConflict()
                    if version.get("evaluation_artifact_sha256") != (
                        dict(iteration.get("result") or {}).get(
                            "evaluation_artifact_sha256"
                        )
                        or None
                    ):
                        raise _RuleStateConflict()
                    artifact_identity = verify_rule_version_artifact(version, snapshot)
                    self._insert_rule_version_idempotently(cur, version)
                    cur.execute(
                        """
                        UPDATE rule_runtime_state
                        SET revision = revision + 1,
                            payload = %s::jsonb,
                            active_version_id = %s,
                            updated_at = now()
                        WHERE scope = %s AND revision = %s
                          AND active_version_id = %s
                        RETURNING revision
                        """,
                        (
                            _json(snapshot),
                            version_id,
                            scope,
                            expected_revision,
                            target_version_id,
                        ),
                    )
                    state_row = cur.fetchone()
                    if state_row is None:
                        raise _RuleStateConflict()
                    rolled_back_at = datetime.now(timezone.utc).isoformat()
                    iteration.update(
                        {
                            "status": "rolled_back",
                            "rollback_version_id": version_id,
                            "rollback_actor": actor,
                            "rollback_reason": reason,
                            "rolled_back_at": rolled_back_at,
                            "updated_at": rolled_back_at,
                            "rollback_artifact_manifest_sha256": artifact_identity[
                                "manifest_sha256"
                            ],
                            "rollback_artifact_signature_status": artifact_identity[
                                "status"
                            ],
                            "rollback_artifact_key_id": artifact_identity["key_id"],
                        }
                    )
                    cur.execute(
                        """
                        UPDATE iteration_runs
                        SET status = 'rolled_back',
                            payload = %s::jsonb,
                            updated_at = %s
                        WHERE iteration_id = %s AND status = 'promoted'
                        RETURNING payload
                        """,
                        (_json(iteration), rolled_back_at, iteration_id),
                    )
                    updated = cur.fetchone()
                    if updated is None:
                        raise _RuleStateConflict()
                    cur.execute(
                        """
                        INSERT INTO iteration_events (iteration_id, event_type, detail)
                        VALUES (%s, 'iteration.rolled_back', %s::jsonb)
                        """,
                        (
                            iteration_id,
                            _json(
                                {
                                    "actor": actor,
                                    "reason": reason,
                                    "version_id": version_id,
                                    "runtime_revision": int(state_row[0]),
                                    "artifact_manifest_sha256": artifact_identity[
                                        "manifest_sha256"
                                    ],
                                }
                            ),
                        ),
                    )
                    compliance_detail = dict(audit_detail or {})
                    compliance_detail.update(
                        {
                            "reason": reason,
                            "status": "rolled_back",
                            "rollback_version_id": version_id,
                            "artifact_manifest_sha256": artifact_identity[
                                "manifest_sha256"
                            ],
                            "artifact_signature_status": artifact_identity["status"],
                            "artifact_key_id": artifact_identity["key_id"],
                            "runtime_revision": int(state_row[0]),
                        }
                    )
                    self._append_audit_with_cursor(
                        cur,
                        "iteration.rollback",
                        "iteration",
                        iteration_id,
                        compliance_detail,
                        actor_id=actor,
                        credential_id=credential_id,
                    )
                    return {
                        "iteration": _maybe_json(updated[0]),
                        "revision": int(state_row[0]),
                    }
        except _RuleStateConflict:
            return None
