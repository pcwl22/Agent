"""Provision a recoverable local administrator credential for localhost use."""
from __future__ import annotations

import argparse
import hashlib
import json
import secrets
from pathlib import Path

from dotenv import dotenv_values


DEFAULT_ENV_FILE = Path(".env")
DEFAULT_KEY_FILE = Path("data/secrets/local-admin-api-key.txt")
_CREDENTIAL_ID = "local-admin"


def bootstrap_local_admin(
    env_file: Path,
    key_file: Path,
    *,
    rotate: bool = False,
    api_key: str | None = None,
) -> bool:
    """Create or verify the local-admin credential; return True when rotated."""
    if not env_file.is_file():
        raise RuntimeError(f"environment file does not exist: {env_file}")
    values = dotenv_values(env_file)
    raw_credentials = str(values.get("APP_API_CREDENTIALS_JSON") or "[]")
    try:
        credentials = json.loads(raw_credentials)
    except json.JSONDecodeError as exc:
        raise RuntimeError("APP_API_CREDENTIALS_JSON is not valid JSON") from exc
    if not isinstance(credentials, list):
        raise RuntimeError("APP_API_CREDENTIALS_JSON must be a JSON array")

    existing = next(
        (
            item
            for item in credentials
            if isinstance(item, dict) and item.get("credential_id") == _CREDENTIAL_ID
        ),
        None,
    )
    if existing is not None and key_file.is_file() and not rotate:
        stored_key = key_file.read_text(encoding="utf-8").strip()
        stored_digest = hashlib.sha256(stored_key.encode("utf-8")).hexdigest()
        if stored_key and stored_digest == existing.get("key_sha256"):
            return False
        raise RuntimeError(
            "local-admin metadata and key file differ; rerun with --rotate"
        )
    if existing is not None and not rotate:
        raise RuntimeError("local-admin already exists; rerun with --rotate")

    plaintext = api_key or secrets.token_urlsafe(48)
    credential = {
        "credential_id": _CREDENTIAL_ID,
        "actor_id": "local-admin",
        "tenant_id": "default",
        "roles": ["system_admin"],
        "scopes": ["*"],
        "key_sha256": hashlib.sha256(plaintext.encode("utf-8")).hexdigest(),
        "expires_at": None,
        "revoked": False,
    }
    credentials = [
        item
        for item in credentials
        if not (isinstance(item, dict) and item.get("credential_id") == _CREDENTIAL_ID)
    ]
    credentials.append(credential)
    _set_env_value(
        env_file,
        "APP_API_CREDENTIALS_JSON",
        json.dumps(credentials, ensure_ascii=False, separators=(",", ":")),
    )
    key_file.parent.mkdir(parents=True, exist_ok=True)
    key_file.write_text(plaintext + "\n", encoding="utf-8")
    try:
        key_file.chmod(0o600)
    except OSError:
        pass
    return True


def _set_env_value(path: Path, name: str, value: str) -> None:
    lines = path.read_text(encoding="utf-8").splitlines()
    replacement = f"{name}={value}"
    updated: list[str] = []
    replaced = False
    for line in lines:
        if line.startswith(f"{name}="):
            if not replaced:
                updated.append(replacement)
                replaced = True
            continue
        updated.append(line)
    if not replaced:
        updated.append(replacement)
    path.write_text("\n".join(updated) + "\n", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env-file", type=Path, default=DEFAULT_ENV_FILE)
    parser.add_argument("--key-file", type=Path, default=DEFAULT_KEY_FILE)
    parser.add_argument("--rotate", action="store_true")
    args = parser.parse_args()
    changed = bootstrap_local_admin(
        args.env_file,
        args.key_file,
        rotate=args.rotate,
    )
    state = "created" if changed else "already valid"
    print(f"local-admin credential {state}; plaintext key file: {args.key_file}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
