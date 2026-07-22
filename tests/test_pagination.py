from __future__ import annotations

import pytest

from app.pagination import decode_cursor, encode_cursor, paginate_items


def test_keyset_pagination_is_stable_when_timestamps_match():
    items = [
        {"candidate_id": "cand-b", "created_at": "2026-07-20T01:00:00+00:00"},
        {"candidate_id": "cand-a", "created_at": "2026-07-20T01:00:00+00:00"},
        {"candidate_id": "cand-c", "created_at": "2026-07-19T01:00:00+00:00"},
    ]

    first = paginate_items(
        items,
        limit=2,
        cursor=None,
        id_key="candidate_id",
        descending=True,
    )
    second = paginate_items(
        items,
        limit=2,
        cursor=first["next_cursor"],
        id_key="candidate_id",
        descending=True,
    )

    assert [item["candidate_id"] for item in first["items"]] == ["cand-b", "cand-a"]
    assert first["has_more"] is True
    assert [item["candidate_id"] for item in second["items"]] == ["cand-c"]
    assert second["has_more"] is False
    assert second["next_cursor"] is None


def test_invalid_cursor_is_rejected():
    with pytest.raises(ValueError, match="分页游标无效"):
        decode_cursor("not-a-cursor")


def test_cursor_with_invalid_timestamp_is_rejected_before_reaching_database():
    with pytest.raises(ValueError, match="分页游标无效"):
        decode_cursor(encode_cursor("not-a-timestamp", "sample-1"))


def test_oversized_cursor_is_rejected_before_base64_decoding():
    with pytest.raises(ValueError, match="分页游标无效"):
        decode_cursor("a" * 4097)
