"""Stable keyset pagination shared by stores and HTTP routes."""
from __future__ import annotations

import base64
import json
from datetime import datetime
from typing import Any, Callable, Iterable


_MAX_CURSOR_LENGTH = 4096


def encode_cursor(created_at: str, item_id: str) -> str:
    payload = json.dumps(
        {"created_at": str(created_at), "id": str(item_id)},
        ensure_ascii=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return base64.urlsafe_b64encode(payload).decode("ascii").rstrip("=")


def decode_cursor(cursor: str | None) -> tuple[str, str] | None:
    if not cursor:
        return None
    if len(cursor) > _MAX_CURSOR_LENGTH:
        raise ValueError("分页游标无效")
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        payload = json.loads(base64.urlsafe_b64decode(padded).decode("utf-8"))
        created_at = payload["created_at"]
        item_id = payload["id"]
    except (KeyError, TypeError, ValueError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("分页游标无效") from exc
    if not isinstance(created_at, str) or not created_at or not isinstance(item_id, str) or not item_id:
        raise ValueError("分页游标无效")
    try:
        datetime.fromisoformat(created_at)
    except ValueError as exc:
        raise ValueError("分页游标无效") from exc
    return created_at, item_id


def paginate_items(
    items: Iterable[dict[str, Any]],
    *,
    limit: int,
    cursor: str | None,
    id_key: str,
    descending: bool,
    created_key: str = "created_at",
    sort_key: Callable[[dict[str, Any]], tuple[str, str]] | None = None,
) -> dict[str, Any]:
    """Paginate an in-memory list using the same keyset semantics as SQL."""
    position = decode_cursor(cursor)
    key_fn = sort_key or (
        lambda item: (str(item.get(created_key) or ""), str(item.get(id_key) or ""))
    )
    ordered = sorted(items, key=key_fn, reverse=descending)
    if position is not None:
        if descending:
            ordered = [item for item in ordered if key_fn(item) < position]
        else:
            ordered = [item for item in ordered if key_fn(item) > position]
    page = ordered[: max(1, min(int(limit), 200)) + 1]
    has_more = len(page) > max(1, min(int(limit), 200))
    page = page[: max(1, min(int(limit), 200))]
    next_cursor = encode_cursor(*key_fn(page[-1])) if has_more and page else None
    return {"items": page, "next_cursor": next_cursor, "has_more": has_more}
