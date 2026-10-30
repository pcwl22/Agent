"""Append-only audit chain."""

from __future__ import annotations

from typing import Any

from app.models import AuditLogEntry
from app.ports.errors import AuditWriteError
from app.repositories.postgres.rows import _json, _maybe_json, _optional_text


class AuditMixin:
    """Append-only audit chain."""

    def _add_audit(
        self,
        action: str,
        resource_type: str,
        resource_id: str,
        detail: dict[str, Any] | None = None,
    ) -> AuditLogEntry:
        payload = detail or {}
        return self._append_audit(
            action,
            resource_type,
            resource_id,
            payload,
            actor_id=_optional_text(payload.get("actor_id")),
            credential_id=_optional_text(payload.get("credential_id")),
            request_id=_optional_text(payload.get("request_id")),
            request_method=_optional_text(payload.get("request_method")),
            request_path=_optional_text(payload.get("request_path")),
        )

    def _append_audit(
        self,
        action: str,
        resource_type: str,
        resource_id: str,
        detail: dict[str, Any] | None = None,
        *,
        actor_id: str | None = None,
        credential_id: str | None = None,
        request_id: str | None = None,
        request_method: str | None = None,
        request_path: str | None = None,
    ) -> AuditLogEntry:
        payload = detail or {}
        with self._connect() as conn:
            with conn.cursor() as cur:
                row = self._append_audit_with_cursor(
                    cur,
                    action,
                    resource_type,
                    resource_id,
                    payload,
                    actor_id=actor_id,
                    credential_id=credential_id,
                    request_id=request_id,
                    request_method=request_method,
                    request_path=request_path,
                )
        return self._audit_entry_from_row(row)

    def _append_audit_with_cursor(
        self,
        cur: Any,
        action: str,
        resource_type: str,
        resource_id: str,
        detail: dict[str, Any] | None = None,
        *,
        actor_id: str | None = None,
        credential_id: str | None = None,
        request_id: str | None = None,
        request_method: str | None = None,
        request_path: str | None = None,
    ) -> Any:
        """Append using an existing transaction; failures must abort its caller."""
        try:
            cur.execute(
                """
                SELECT id, tenant_id, tenant_sequence, prev_hash, event_hash,
                       action, resource_type, resource_id, detail,
                       actor_id, credential_id, request_id, request_method,
                       request_path, created_at
                FROM append_audit_event(
                    %s, %s, %s, %s::jsonb, %s, %s, %s, %s, %s
                )
                """,
                (
                    action,
                    resource_type,
                    resource_id,
                    _json(detail or {}),
                    actor_id,
                    credential_id,
                    request_id,
                    request_method,
                    request_path,
                ),
            )
            row = cur.fetchone()
            if row is None:
                raise RuntimeError("append_audit_event returned no row")
            return row
        except AuditWriteError:
            raise
        except Exception as exc:
            raise AuditWriteError("关键审计日志写入失败，状态变更已回滚") from exc

    def _append_audit_record_with_cursor(
        self,
        cur: Any,
        audit: dict[str, Any],
    ) -> Any:
        return self._append_audit_with_cursor(
            cur,
            audit["action"],
            audit["resource_type"],
            audit["resource_id"],
            audit.get("detail") or {},
            actor_id=audit.get("actor_id"),
            credential_id=audit.get("credential_id"),
            request_id=audit.get("request_id"),
            request_method=audit.get("request_method"),
            request_path=audit.get("request_path"),
        )

    @staticmethod
    def _audit_entry_from_row(row: Any) -> AuditLogEntry:
        return AuditLogEntry(
            id=row[0],
            tenant_id=row[1],
            tenant_sequence=row[2],
            prev_hash=row[3],
            event_hash=row[4],
            action=row[5],
            resource_type=row[6],
            resource_id=row[7],
            detail=_maybe_json(row[8]),
            actor_id=row[9],
            credential_id=row[10],
            request_id=row[11],
            request_method=row[12],
            request_path=row[13],
            created_at=row[14],
        )

    def _list_audit_logs(self, limit: int = 50) -> list[AuditLogEntry]:
        limit = max(1, min(int(limit), 500))
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT id, tenant_id, tenant_sequence, prev_hash, event_hash,
                           action, resource_type, resource_id, detail,
                           actor_id, credential_id, request_id, request_method,
                           request_path, created_at
                    FROM audit_logs ORDER BY tenant_sequence DESC LIMIT %s
                    """,
                    (limit,),
                )
                rows = cur.fetchall()
        return [
            AuditLogEntry(
                id=row[0],
                tenant_id=row[1],
                tenant_sequence=row[2],
                prev_hash=row[3],
                event_hash=row[4],
                action=row[5],
                resource_type=row[6],
                resource_id=row[7],
                detail=_maybe_json(row[8]),
                actor_id=row[9],
                credential_id=row[10],
                request_id=row[11],
                request_method=row[12],
                request_path=row[13],
                created_at=row[14],
            )
            for row in rows
        ]

    def _verify_audit_chain(self) -> dict[str, Any]:
        """Recompute this tenant's full chain and compare its locked head."""
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT tenant_sequence, prev_hash, event_hash,
                           compute_audit_event_hash(
                               tenant_id, tenant_sequence, prev_hash, action,
                               resource_type, resource_id, detail, actor_id,
                               credential_id, request_id, request_method,
                               request_path, created_at
                           ) AS computed_hash
                    FROM audit_logs
                    ORDER BY tenant_sequence
                    """
                )
                rows = cur.fetchall()
                cur.execute(
                    """
                    SELECT last_sequence, last_event_hash
                    FROM audit_chain_heads
                    WHERE tenant_id = current_setting('app.tenant_id', true)
                    """
                )
                head = cur.fetchone()

        errors: list[str] = []
        expected_sequence = 1
        expected_previous = "0" * 64
        for sequence, previous_hash, event_hash, computed_hash in rows:
            if sequence != expected_sequence:
                errors.append(
                    f"sequence gap: expected {expected_sequence}, found {sequence}"
                )
            if previous_hash != expected_previous:
                errors.append(f"previous hash mismatch at sequence {sequence}")
            if event_hash != computed_hash:
                errors.append(f"event hash mismatch at sequence {sequence}")
            expected_sequence = sequence + 1
            expected_previous = event_hash

        expected_head = (len(rows), expected_previous)
        actual_head = tuple(head) if head else (0, "0" * 64)
        if actual_head != expected_head:
            errors.append(
                "chain head mismatch: "
                f"expected {expected_head[0]}:{expected_head[1]}, "
                f"found {actual_head[0]}:{actual_head[1]}"
            )
        return {
            "tenant_id": self.tenant_id,
            "valid": not errors,
            "event_count": len(rows),
            "last_sequence": actual_head[0],
            "last_event_hash": actual_head[1],
            "errors": errors,
        }
