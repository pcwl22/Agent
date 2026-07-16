"""Fail-closed helpers preventing integration tests from targeting deployment data."""
from __future__ import annotations

from urllib.parse import urlsplit


def database_identity(url: str) -> tuple[str, int, str] | None:
    value = url.strip()
    if not value:
        return None
    normalized = value.replace("postgresql+psycopg://", "postgresql://", 1)
    parsed = urlsplit(normalized)
    if parsed.scheme not in {"postgresql", "postgres"} or not parsed.hostname:
        return None
    return (
        parsed.hostname.lower(),
        parsed.port or 5432,
        parsed.path.lstrip("/"),
    )


def test_database_matches_deployment(test_url: str, deployment_url: str) -> bool:
    test_identity = database_identity(test_url)
    deployment_identity = database_identity(deployment_url)
    return bool(test_identity and test_identity == deployment_identity)
