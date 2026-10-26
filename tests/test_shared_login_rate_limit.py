from __future__ import annotations

import json
import os
import uuid
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.auth import build_password_hash
from app.config import settings
from app.dependencies import get_store
from app.login_rate_limit import LoginRateLimiter
from app.routers.identity import router as identity_router


def test_login_uses_shared_store_failure_budget(monkeypatch, tmp_path):
    secret_file = tmp_path / "session-secret"
    secret_file.write_bytes(b"s" * 48)
    users = [
        {
            "username": "alice",
            "actor_id": "actor-alice",
            "tenant_id": "tenant-a",
            "roles": ["contract_reviewer"],
            "scopes": ["contract:review"],
            "password_hash": build_password_hash("correct-password", salt=b"test-salt"),
            "enabled": True,
        }
    ]
    monkeypatch.setattr(settings, "app_users_json", json.dumps(users))
    monkeypatch.setattr(settings, "app_session_secret_file", str(secret_file))
    monkeypatch.setattr(settings, "login_rate_limit_failures", 2)
    backend = LoginRateLimiter()

    class SharedStore:
        def login_rate_limit_retry_after(self, key, *, window_seconds):
            return backend.retry_after(
                key,
                max_failures=2,
                window_seconds=window_seconds,
                block_seconds=60,
            )

        def login_rate_limit_record_failure(self, key, **policy):
            backend.record_failure(key, **policy)

        def login_rate_limit_record_success(self, key):
            backend.record_success(key)

    app = FastAPI()
    app.include_router(identity_router)
    app.dependency_overrides[get_store] = SharedStore

    with TestClient(app) as client:
        assert client.post(
            "/auth/login", json={"username": "alice", "password": "bad"}
        ).status_code == 401
        assert client.post(
            "/auth/login", json={"username": "alice", "password": "bad"}
        ).status_code == 401
        blocked = client.post(
            "/auth/login", json={"username": "alice", "password": "bad"}
        )

    assert blocked.status_code == 429


def test_postgres_login_failure_budget_is_shared_across_store_instances():
    database_url = os.getenv("TEST_DATABASE_URL")
    if not database_url:
        pytest.skip("Set TEST_DATABASE_URL to run shared login limiter integration test")

    from app.postgres_store import PostgresStore

    limiter_key = f"integration:{uuid.uuid4().hex}"
    stores = (PostgresStore(database_url), PostgresStore(database_url))
    policy = {
        "max_failures": 8,
        "window_seconds": 60,
        "block_seconds": 60,
    }
    try:
        with ThreadPoolExecutor(max_workers=8) as executor:
            futures = [
                executor.submit(
                    stores[index % len(stores)].views.auth.login_rate_limit_record_failure,
                    limiter_key,
                    **policy,
                )
                for index in range(policy["max_failures"])
            ]
            for future in futures:
                future.result()

        assert stores[1].views.auth.login_rate_limit_retry_after(
            limiter_key,
            window_seconds=policy["window_seconds"],
        ) is not None

        stores[0].views.auth.login_rate_limit_record_success(limiter_key)
        assert stores[1].views.auth.login_rate_limit_retry_after(
            limiter_key,
            window_seconds=policy["window_seconds"],
        ) is None
    finally:
        for store in stores:
            try:
                store.views.auth.login_rate_limit_record_success(limiter_key)
            finally:
                store.close()
