"""Row mappers and JSON helpers shared by the PostgreSQL mixins."""

from __future__ import annotations

import hashlib
import json
from typing import Any

from app.models import ReviewJob


def _payload_sha256(value: Any) -> str:
    return hashlib.sha256(_canonical_json(value).encode("utf-8")).hexdigest()


def _job_from_row(row) -> ReviewJob:
    return ReviewJob(
        job_id=row[0],
        status=row[1],
        filename=row[2],
        payload_path=row[3],
        use_span_extraction=bool(row[4]),
        review_perspective=row[5],
        report_id=row[6],
        error=row[7],
        attempts=row[8],
        max_attempts=row[9],
        next_run_at=row[10],
        last_error_code=row[11],
        last_error_at=row[12],
        dead_lettered_at=row[13],
        lease_owner=row[14],
        lease_expires_at=row[15],
        heartbeat_at=row[16],
        created_at=row[17],
        updated_at=row[18],
        enqueued_at=row[19] if len(row) > 19 else None,
        first_started_at=row[20] if len(row) > 20 else None,
        completed_at=row[21] if len(row) > 21 else None,
        cycle_attempts=row[22] if len(row) > 22 else None,
    )


def _canonical_json(value: Any) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )


def _maybe_json(value: Any) -> Any:
    if isinstance(value, str):
        return json.loads(value)
    return value


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)


def _optional_text(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None
