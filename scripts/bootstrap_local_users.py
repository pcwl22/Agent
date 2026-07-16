"""Provision local login users from the configured actor metadata."""
from __future__ import annotations

import json
import secrets
from pathlib import Path

from dotenv import dotenv_values

from app.auth import build_password_hash


DEFAULT_ENV_FILE = Path(".env")
DEFAULT_USER_SECRET_DIR = Path("data/secrets/users")
DEFAULT_SESSION_SECRET_FILE = Path("data/secrets/session-secret.txt")
_DEFAULT_IDENTITIES: list[dict[str, object]] = [
    {
        "actor_id": "contract-maker-1",
        "tenant_id": "default",
        "roles": ["contract_reviewer", "rule_proposer"],
        "scopes": [
            "contract:review",
            "evaluation:read",
            "evaluation:write",
            "rules:read",
            "rules:test",
            "iteration:read",
            "iteration:evaluate",
        ],
    },
    {
        "actor_id": "evaluation-checker-1",
        "tenant_id": "default",
        "roles": ["evaluation_curator", "rule_approver", "release_manager"],
        "scopes": [
            "evaluation:read",
            "evaluation:verify",
            "rules:read",
            "rules:test",
            "iteration:read",
            "iteration:approve",
            "iteration:deploy",
            "iteration:rollback",
        ],
    },
    {
        "actor_id": "local-admin",
        "tenant_id": "default",
        "roles": ["system_admin"],
        "scopes": ["*"],
    },
]


def bootstrap_local_users(
    env_file: Path,
    user_secret_dir: Path,
    session_secret_file: Path,
    *,
    rotate: bool = False,
) -> list[Path]:
    if not env_file.is_file():
        raise RuntimeError(f"environment file does not exist: {env_file}")
    values = dotenv_values(env_file)
    credentials = _load_json_list(values.get("APP_API_CREDENTIALS_JSON"), "APP_API_CREDENTIALS_JSON")
    identities = credentials or _DEFAULT_IDENTITIES

    existing = _load_json_list(values.get("APP_USERS_JSON"), "APP_USERS_JSON")
    existing_by_username = {str(item.get("username")): item for item in existing if isinstance(item, dict)}
    user_secret_dir.mkdir(parents=True, exist_ok=True)
    user_items: list[dict[str, object]] = []
    password_files: list[Path] = []
    for credential in identities:
        username = str(credential["actor_id"]).strip()
        password_file = user_secret_dir / f"{username}.password.txt"
        current = existing_by_username.get(username)
        if current and password_file.is_file() and not rotate:
            password_hash = str(current["password_hash"])
        else:
            password = secrets.token_urlsafe(24)
            password_file.write_text(password + "\n", encoding="utf-8")
            password_hash = build_password_hash(password)
        try:
            password_file.chmod(0o600)
        except OSError:
            pass
        password_files.append(password_file)
        user_items.append(
            {
                "username": username,
                "actor_id": username,
                "tenant_id": credential["tenant_id"],
                "roles": credential["roles"],
                "scopes": credential["scopes"],
                "password_hash": password_hash,
                "enabled": True,
            }
        )

    session_secret_file.parent.mkdir(parents=True, exist_ok=True)
    if rotate or not session_secret_file.is_file():
        session_secret_file.write_bytes(secrets.token_bytes(48))
    try:
        session_secret_file.chmod(0o600)
    except OSError:
        pass

    _set_env_value(env_file, "APP_USERS_JSON", json.dumps(user_items, ensure_ascii=False, separators=(",", ":")))
    _set_env_value(env_file, "APP_SESSION_SECRET_FILE", str(session_secret_file).replace("\\", "/"))
    return password_files


def _load_json_list(value: object, name: str) -> list[dict[str, object]]:
    raw = str(value or "[]")
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"{name} must be valid JSON") from exc
    if not isinstance(payload, list) or any(not isinstance(item, dict) for item in payload):
        raise RuntimeError(f"{name} must be a JSON array of objects")
    return payload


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
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env-file", type=Path, default=DEFAULT_ENV_FILE)
    parser.add_argument("--user-secret-dir", type=Path, default=DEFAULT_USER_SECRET_DIR)
    parser.add_argument("--session-secret-file", type=Path, default=DEFAULT_SESSION_SECRET_FILE)
    parser.add_argument("--rotate", action="store_true")
    args = parser.parse_args()
    password_files = bootstrap_local_users(
        args.env_file,
        args.user_secret_dir,
        args.session_secret_file,
        rotate=args.rotate,
    )
    print("local login users provisioned; password files:")
    for path in password_files:
        print(f"- {path}")
    print(f"session secret file: {args.session_secret_file}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
