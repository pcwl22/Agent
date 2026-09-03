from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.requests import Request

from app import dependencies
from app.auth import (
    ActorContext,
    actor_from_session,
    build_password_hash,
    create_session_token,
    verify_password,
)
from app.config import Settings
from app.config import settings as global_settings
from app.routers.identity import router as identity_router


def _user_payload(password: str = "correct-password") -> dict[str, object]:
    return {
        "username": "alice",
        "actor_id": "actor-alice",
        "tenant_id": "tenant-a",
        "roles": ["rule_proposer"],
        "scopes": ["contract:review"],
        "password_hash": build_password_hash(password, salt=b"test-salt"),
        "enabled": True,
    }


def test_password_hash_is_salted_and_verifiable():
    digest = build_password_hash("correct-password", salt=b"test-salt")

    assert digest.startswith("pbkdf2_sha256:")
    assert verify_password("correct-password", digest) is True
    assert verify_password("wrong-password", digest) is False


def test_session_token_round_trip_and_tamper_rejection():
    secret = b"session-secret"
    token = create_session_token("alice", secret, ttl_seconds=300, now=1_700_000_000)
    users = Settings(app_users_json=json.dumps([_user_payload()])).users

    assert actor_from_session(token, users, secret, now=1_700_000_100).actor_id == "actor-alice"
    with pytest.raises(ValueError, match="session"):
        actor_from_session(token + "x", users, secret, now=1_700_000_100)


def test_settings_parse_users_without_plaintext_passwords(tmp_path: Path):
    payload = json.dumps([_user_payload()])
    settings = Settings(
        app_users_json=payload,
        app_session_secret_file=str(tmp_path / "session-secret"),
    )

    assert settings.users[0].username == "alice"
    assert settings.users[0].password_hash != "correct-password"


def test_session_secret_is_cached_until_explicit_reload(monkeypatch, tmp_path: Path):
    from app import auth

    secret_file = tmp_path / "session-secret"
    secret_file.write_bytes(b"a" * 48)
    monkeypatch.setattr(global_settings, "app_session_secret_file", str(secret_file))
    auth.clear_session_secret_cache()

    assert auth.session_secret() == b"a" * 48
    secret_file.write_bytes(b"b" * 48)
    assert auth.session_secret() == b"a" * 48

    auth.clear_session_secret_cache()
    assert auth.session_secret() == b"b" * 48


def test_disabled_user_cannot_be_authenticated():
    from app.auth import authenticate_user

    settings = Settings(
        app_users_json=json.dumps([{**_user_payload(), "enabled": False}]),
    )

    assert authenticate_user(settings.users, "alice", "correct-password") is None


def test_auth_cookie_has_no_api_key_header_dependency():
    from app.auth import actor_from_session

    secret = b"session-secret"
    token = create_session_token("alice", secret, ttl_seconds=300, now=1_700_000_000)
    users = Settings(app_users_json=json.dumps([_user_payload()])).users

    actor = actor_from_session(token, users, secret, now=1_700_000_100)
    assert actor == ActorContext(
        actor_id="actor-alice",
        roles=frozenset({"rule_proposer"}),
        scopes=frozenset({"contract:review"}),
        auth_method="session",
        tenant_id="tenant-a",
        credential_id="user:alice",
    )


def test_login_cookie_authenticates_auth_me_and_logout(monkeypatch, tmp_path: Path):
    secret_file = tmp_path / "session-secret"
    secret_file.write_bytes(b"s" * 48)
    monkeypatch.setattr(global_settings, "app_users_json", json.dumps([_user_payload()]))
    monkeypatch.setattr(global_settings, "app_session_secret_file", str(secret_file))
    monkeypatch.setattr(global_settings, "app_session_ttl_seconds", 3600)
    app = FastAPI()
    app.include_router(identity_router)

    with TestClient(app) as client:
        failed = client.post("/auth/login", json={"username": "alice", "password": "wrong"})
        assert failed.status_code == 401
        assert failed.json()["detail"] == "用户名或密码错误"

        logged_in = client.post(
            "/auth/login",
            json={"username": "alice", "password": "correct-password"},
        )
        assert logged_in.status_code == 200
        assert logged_in.json()["actor_id"] == "actor-alice"
        assert "contract_agent_session=" in logged_in.headers["set-cookie"]
        assert "HttpOnly" in logged_in.headers["set-cookie"]

        me = client.get("/auth/me")
        assert me.status_code == 200
        assert me.json()["auth_method"] == "session"

        logged_out = client.post("/auth/logout")
        assert logged_out.status_code == 200
        assert logged_out.json() == {"ok": True}
        assert client.get("/auth/me").status_code == 401


def test_logout_revokes_stolen_cookie_in_shared_session_store(monkeypatch, tmp_path: Path):
    class SessionStore:
        def __init__(self) -> None:
            self.active: set[str] = set()

        def create_auth_session(self, session_id: str, username: str, expires_at: int) -> None:
            self.active.add(session_id)

        def revoke_auth_session(self, session_id: str) -> None:
            self.active.discard(session_id)

        def is_auth_session_active(self, session_id: str) -> bool:
            return session_id in self.active

    secret_file = tmp_path / "session-secret"
    secret_file.write_bytes(b"s" * 48)
    monkeypatch.setattr(global_settings, "app_users_json", json.dumps([_user_payload()]))
    monkeypatch.setattr(global_settings, "app_session_secret_file", str(secret_file))
    store = SessionStore()
    dependencies.set_store_override(store)
    app = FastAPI()
    app.include_router(identity_router)
    try:
        with TestClient(app) as client:
            assert client.post(
                "/auth/login",
                json={"username": "alice", "password": "correct-password"},
            ).status_code == 200
            stolen = client.cookies.get("contract_agent_session")
            assert stolen
            assert client.post("/auth/logout").status_code == 200

        with TestClient(app) as attacker:
            attacker.cookies.set("contract_agent_session", stolen)
            assert attacker.get("/auth/me").status_code == 401
    finally:
        dependencies.reset_overrides()


def test_login_rate_limit_blocks_repeated_failures(monkeypatch, tmp_path: Path):
    from app.routers import identity as identity_module

    secret_file = tmp_path / "session-secret"
    secret_file.write_bytes(b"s" * 48)
    monkeypatch.setattr(global_settings, "app_users_json", json.dumps([_user_payload()]))
    monkeypatch.setattr(global_settings, "app_session_secret_file", str(secret_file))
    monkeypatch.setattr(global_settings, "login_rate_limit_failures", 2, raising=False)
    monkeypatch.setattr(global_settings, "login_rate_limit_window_seconds", 60, raising=False)
    monkeypatch.setattr(global_settings, "login_rate_limit_block_seconds", 60, raising=False)
    identity_module.login_limiter.reset()

    app = FastAPI()
    app.include_router(identity_router)

    with TestClient(app) as client:
        assert client.post("/auth/login", json={"username": "alice", "password": "bad"}).status_code == 401
        assert client.post("/auth/login", json={"username": "alice", "password": "bad"}).status_code == 401
        blocked = client.post("/auth/login", json={"username": "alice", "password": "bad"})

    assert blocked.status_code == 429
    assert blocked.headers["retry-after"] == "60"
    identity_module.login_limiter.reset()


def test_login_ip_budget_blocks_rotating_unknown_usernames(monkeypatch, tmp_path: Path):
    from app.routers import identity as identity_module

    secret_file = tmp_path / "session-secret"
    secret_file.write_bytes(b"s" * 48)
    monkeypatch.setattr(global_settings, "app_users_json", json.dumps([_user_payload()]))
    monkeypatch.setattr(global_settings, "app_session_secret_file", str(secret_file))
    monkeypatch.setattr(global_settings, "login_rate_limit_failures", 8, raising=False)
    monkeypatch.setattr(global_settings, "login_rate_limit_ip_failures", 2, raising=False)
    monkeypatch.setattr(global_settings, "login_rate_limit_window_seconds", 60, raising=False)
    monkeypatch.setattr(global_settings, "login_rate_limit_block_seconds", 60, raising=False)
    identity_module.login_limiter.reset()
    app = FastAPI()
    app.include_router(identity_router)

    with TestClient(app) as client:
        assert client.post(
            "/auth/login", json={"username": "missing-a", "password": "bad"}
        ).status_code == 401
        assert client.post(
            "/auth/login", json={"username": "missing-b", "password": "bad"}
        ).status_code == 401
        blocked = client.post(
            "/auth/login", json={"username": "missing-c", "password": "bad"}
        )

    assert blocked.status_code == 429
    identity_module.login_limiter.reset()


def test_login_client_ip_uses_untrusted_address_from_trusted_proxy_chain(monkeypatch):
    from app.routers import identity as identity_module

    monkeypatch.setattr(
        global_settings,
        "trusted_proxy_networks",
        "172.16.0.0/12,127.0.0.1/32",
        raising=False,
    )
    request = Request(
        {
            "type": "http",
            "client": ("172.20.0.8", 43100),
            "headers": [
                (b"x-forwarded-for", b"198.51.100.99, 203.0.113.41, 172.20.0.7")
            ],
        }
    )

    assert identity_module._login_client_ip(request) == "203.0.113.41"


def test_login_client_ip_ignores_forwarded_header_from_untrusted_peer(monkeypatch):
    from app.routers import identity as identity_module

    monkeypatch.setattr(
        global_settings,
        "trusted_proxy_networks",
        "172.16.0.0/12,127.0.0.1/32",
        raising=False,
    )
    request = Request(
        {
            "type": "http",
            "client": ("203.0.113.50", 43100),
            "headers": [(b"x-forwarded-for", b"198.51.100.99")],
        }
    )

    assert identity_module._login_client_ip(request) == "203.0.113.50"


def test_successful_login_clears_failure_budget(monkeypatch, tmp_path: Path):
    from app.routers import identity as identity_module

    secret_file = tmp_path / "session-secret"
    secret_file.write_bytes(b"s" * 48)
    monkeypatch.setattr(global_settings, "app_users_json", json.dumps([_user_payload()]))
    monkeypatch.setattr(global_settings, "app_session_secret_file", str(secret_file))
    monkeypatch.setattr(global_settings, "login_rate_limit_failures", 2, raising=False)
    monkeypatch.setattr(global_settings, "login_rate_limit_window_seconds", 60, raising=False)
    monkeypatch.setattr(global_settings, "login_rate_limit_block_seconds", 60, raising=False)
    identity_module.login_limiter.reset()
    app = FastAPI()
    app.include_router(identity_router)

    with TestClient(app) as client:
        assert client.post("/auth/login", json={"username": "alice", "password": "bad"}).status_code == 401
        assert client.post(
            "/auth/login", json={"username": "alice", "password": "correct-password"}
        ).status_code == 200
        assert client.post("/auth/login", json={"username": "alice", "password": "bad"}).status_code == 401
        assert client.post("/auth/login", json={"username": "alice", "password": "bad"}).status_code == 401

    identity_module.login_limiter.reset()
