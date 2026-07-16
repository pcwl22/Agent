from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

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
