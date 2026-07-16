from __future__ import annotations

import json
from pathlib import Path

from dotenv import dotenv_values

from app.auth import verify_password
from scripts.bootstrap_local_users import bootstrap_local_users


def test_bootstrap_local_users_creates_hashes_and_secret_files(tmp_path: Path):
    env_file = tmp_path / ".env"
    user_dir = tmp_path / "users"
    session_file = tmp_path / "session-secret"
    env_file.write_text(
        "APP_API_CREDENTIALS_JSON="
        + json.dumps(
            [
                {
                    "actor_id": "admin",
                    "tenant_id": "default",
                    "roles": ["system_admin"],
                    "scopes": ["*"],
                }
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    files = bootstrap_local_users(env_file, user_dir, session_file)
    values = dotenv_values(env_file)
    users = json.loads(str(values["APP_USERS_JSON"]))

    assert files == [user_dir / "admin.password.txt"]
    assert users[0]["username"] == "admin"
    plaintext = files[0].read_text(encoding="utf-8").strip()
    assert verify_password(plaintext, users[0]["password_hash"])
    assert len(session_file.read_bytes()) == 48
    assert plaintext not in str(values["APP_USERS_JSON"])


def test_bootstrap_local_users_is_idempotent_and_rotation_changes_password(tmp_path: Path):
    env_file = tmp_path / ".env"
    user_dir = tmp_path / "users"
    session_file = tmp_path / "session-secret"
    env_file.write_text(
        'APP_API_CREDENTIALS_JSON=[{"actor_id":"admin","tenant_id":"default","roles":[],"scopes":[]}]\n',
        encoding="utf-8",
    )
    bootstrap_local_users(env_file, user_dir, session_file)
    first_password = (user_dir / "admin.password.txt").read_text(encoding="utf-8")
    first_secret = session_file.read_bytes()
    bootstrap_local_users(env_file, user_dir, session_file)
    assert (user_dir / "admin.password.txt").read_text(encoding="utf-8") == first_password
    assert session_file.read_bytes() == first_secret

    bootstrap_local_users(env_file, user_dir, session_file, rotate=True)
    assert (user_dir / "admin.password.txt").read_text(encoding="utf-8") != first_password
    assert session_file.read_bytes() != first_secret


def test_bootstrap_local_users_supports_fresh_env_without_api_credentials(tmp_path: Path):
    env_file = tmp_path / ".env"
    env_file.write_text("APP_API_CREDENTIALS_JSON=[]\n", encoding="utf-8")

    files = bootstrap_local_users(
        env_file,
        tmp_path / "users",
        tmp_path / "session-secret",
    )
    users = json.loads(str(dotenv_values(env_file)["APP_USERS_JSON"]))

    assert {item["username"] for item in users} == {
        "contract-maker-1",
        "evaluation-checker-1",
        "local-admin",
    }
    assert len(files) == 3
