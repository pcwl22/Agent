"""Security contract for the internal Prometheus endpoint."""
from __future__ import annotations

import hashlib
import json

from fastapi.testclient import TestClient

from app.api import app
from app.config import settings


def _credential(*, secret: str, scopes: list[str]) -> dict[str, object]:
    return {
        "credential_id": "prometheus-scraper",
        "actor_id": "prometheus-scraper",
        "tenant_id": "operations",
        "roles": ["monitoring"],
        "scopes": scopes,
        "key_sha256": hashlib.sha256(secret.encode("utf-8")).hexdigest(),
        "expires_at": None,
        "revoked": False,
    }


def test_metrics_requires_dedicated_scope(monkeypatch):
    secret = "metrics-secret"
    monkeypatch.setattr(settings, "app_api_key", "")
    monkeypatch.setattr(
        settings,
        "app_api_credentials_json",
        json.dumps([_credential(secret=secret, scopes=["system:read"])]),
    )

    with TestClient(app) as client:
        assert client.get("/metrics").status_code == 401
        response = client.get("/metrics", headers={"X-API-Key": secret})

    assert response.status_code == 403


def test_metrics_rejects_development_auth_bypass(monkeypatch):
    monkeypatch.setattr(settings, "app_api_key", "")
    monkeypatch.setattr(settings, "app_api_credentials_json", "")
    monkeypatch.setattr(settings, "app_users_json", "")

    with TestClient(app) as client:
        response = client.get("/metrics")

    assert response.status_code == 401


def test_metrics_accepts_internal_scraper_scope(monkeypatch):
    secret = "metrics-secret"
    monkeypatch.setattr(settings, "app_api_key", "")
    monkeypatch.setattr(
        settings,
        "app_api_credentials_json",
        json.dumps([_credential(secret=secret, scopes=["metrics:read"])]),
    )

    with TestClient(app) as client:
        response = client.get("/metrics", headers={"X-API-Key": secret})

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/plain")
    assert "http_requests_total" in response.text
