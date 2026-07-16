from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest
from dotenv import dotenv_values

from scripts.bootstrap_local_admin import bootstrap_local_admin


def test_bootstrap_local_admin_writes_hash_to_env_and_plaintext_to_secret(tmp_path: Path):
    env_file = tmp_path / ".env"
    key_file = tmp_path / "local-admin-api-key.txt"
    env_file.write_text("APP_API_CREDENTIALS_JSON=[]\n", encoding="utf-8")

    changed = bootstrap_local_admin(
        env_file,
        key_file,
        api_key="known-local-key",
    )

    credentials = json.loads(str(dotenv_values(env_file)["APP_API_CREDENTIALS_JSON"]))
    assert changed is True
    assert credentials[0]["credential_id"] == "local-admin"
    assert credentials[0]["key_sha256"] == hashlib.sha256(
        b"known-local-key"
    ).hexdigest()
    assert key_file.read_text(encoding="utf-8").strip() == "known-local-key"
    assert "known-local-key" not in env_file.read_text(encoding="utf-8")


def test_bootstrap_local_admin_is_idempotent_and_requires_explicit_rotation(tmp_path: Path):
    env_file = tmp_path / ".env"
    key_file = tmp_path / "key.txt"
    env_file.write_text("APP_API_CREDENTIALS_JSON=[]\n", encoding="utf-8")
    bootstrap_local_admin(env_file, key_file, api_key="first-key")

    assert bootstrap_local_admin(env_file, key_file) is False
    key_file.write_text("mismatched-key\n", encoding="utf-8")
    with pytest.raises(RuntimeError, match="--rotate"):
        bootstrap_local_admin(env_file, key_file)

    assert bootstrap_local_admin(
        env_file,
        key_file,
        rotate=True,
        api_key="second-key",
    ) is True
