"""API authentication helpers.

The app stays frictionless for local demos: when APP_API_KEY is empty, auth is
disabled. In production, set APP_API_KEY and clients must send it as
`X-API-Key` or `Authorization: Bearer <key>`.
"""
from __future__ import annotations

import secrets

from fastapi import Header, HTTPException

from app.config import settings


def require_api_key(
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
    authorization: str | None = Header(default=None),
) -> None:
    """Validate API key when configured.

    Empty `settings.app_api_key` deliberately disables auth for local use and
    tests. This keeps the same binary deployable in dev and production.
    """
    expected = settings.app_api_key
    if not expected:
        return

    bearer = None
    if authorization and authorization.lower().startswith("bearer "):
        bearer = authorization[7:].strip()

    provided = x_api_key or bearer or ""
    if not secrets.compare_digest(provided, expected):
        raise HTTPException(status_code=401, detail="未授权:缺少或无效的 API key")
