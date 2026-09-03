"""Session and API-key authentication with provider-neutral identity helpers.

Local development can leave authentication settings empty. Browser operators
use signed login sessions; hashed API credentials remain available for
controlled automation clients during migration.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path
from typing import Callable

from fastapi import Cookie, Depends, Header, HTTPException, Request

from app.config import UserAccount, settings
from app.metrics import auth_attempts_total

_PASSWORD_ITERATIONS = 600_000
_SESSION_COOKIE = "contract_agent_session"
_DUMMY_PASSWORD_HASH = "pbkdf2_sha256:600000:ZHVtbXktc2FsdA:ZHVtbXktZGlnZXN0"


@dataclass(frozen=True, slots=True)
class ActorContext:
    """Authenticated caller identity used by authorization and audit.

    The shape is provider-neutral and can later be populated by OIDC or
    service-account authentication without changing route dependencies.
    """

    actor_id: str
    roles: frozenset[str]
    scopes: frozenset[str]
    auth_method: str
    tenant_id: str = "default"
    credential_id: str = ""

    def __post_init__(self) -> None:
        if not self.credential_id:
            object.__setattr__(self, "credential_id", f"{self.auth_method}:{self.actor_id}")


def build_password_hash(password: str, *, salt: bytes | None = None) -> str:
    if not password:
        raise ValueError("password must not be empty")
    salt_bytes = salt or secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), salt_bytes, _PASSWORD_ITERATIONS
    )
    return "pbkdf2_sha256:{}:{}:{}".format(
        _PASSWORD_ITERATIONS,
        _b64(salt_bytes),
        _b64(digest),
    )


def verify_password(password: str, password_hash: str) -> bool:
    try:
        scheme, iterations, salt, expected = password_hash.split(":", 3)
        if scheme != "pbkdf2_sha256":
            return False
        actual = hashlib.pbkdf2_hmac(
            "sha256", password.encode("utf-8"), _unb64(salt), int(iterations)
        )
        return hmac.compare_digest(actual, _unb64(expected))
    except (TypeError, ValueError):
        return False


def authenticate_user(
    users: tuple[UserAccount, ...], username: str, password: str
) -> UserAccount | None:
    normalized = username.strip()
    user = next((item for item in users if item.username == normalized), None)
    if user is None:
        verify_password(password, _DUMMY_PASSWORD_HASH)
        return None
    if not user.enabled or not verify_password(password, user.password_hash):
        return None
    return user


def create_session_token(username: str, secret: bytes, *, ttl_seconds: int, now: int | None = None) -> str:
    issued_at = int(time.time()) if now is None else int(now)
    payload = {
        "username": username,
        "iat": issued_at,
        "exp": issued_at + ttl_seconds,
        "jti": secrets.token_urlsafe(24),
    }
    encoded = _b64(json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8"))
    signature = hmac.new(secret, encoded.encode("ascii"), hashlib.sha256).digest()
    return f"{encoded}.{_b64(signature)}"


def session_claims(token: str, secret: bytes) -> dict[str, object]:
    """Verify a signed session token and return its required claims."""
    if not token or "." not in token:
        raise ValueError("invalid session")
    encoded, provided_signature = token.split(".", 1)
    expected_signature = hmac.new(secret, encoded.encode("ascii"), hashlib.sha256).digest()
    try:
        if not hmac.compare_digest(expected_signature, _unb64(provided_signature)):
            raise ValueError("invalid session")
        payload = json.loads(_unb64(encoded).decode("utf-8"))
        str(payload["username"])
        int(payload["exp"])
        if not str(payload["jti"]):
            raise ValueError("invalid session")
    except (KeyError, TypeError, ValueError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("invalid session") from exc
    return payload


def actor_from_session(
    token: str | None,
    users: tuple[UserAccount, ...],
    secret: bytes,
    *,
    now: int | None = None,
) -> ActorContext:
    try:
        payload = session_claims(token or "", secret)
        username = str(payload["username"])
        expires_at = int(payload["exp"])
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError("invalid session") from exc
    current_time = int(time.time()) if now is None else int(now)
    if expires_at <= current_time:
        raise ValueError("expired session")
    user = next((item for item in users if item.username == username), None)
    if user is None or not user.enabled:
        raise ValueError("invalid session")
    return ActorContext(
        actor_id=user.actor_id,
        roles=user.roles,
        scopes=user.scopes,
        auth_method="session",
        tenant_id=user.tenant_id,
        credential_id=f"user:{user.username}",
    )


def session_secret() -> bytes:
    if not settings.app_session_secret_file:
        raise RuntimeError("APP_SESSION_SECRET_FILE is not configured")
    return _read_session_secret(settings.app_session_secret_file)


@lru_cache(maxsize=4)
def _read_session_secret(secret_file: str) -> bytes:
    try:
        value = Path(secret_file).read_bytes().strip()
    except OSError as exc:
        raise RuntimeError("APP_SESSION_SECRET_FILE is not readable") from exc
    if len(value) < 32:
        raise RuntimeError("APP_SESSION_SECRET_FILE must contain at least 32 bytes")
    return value


def clear_session_secret_cache() -> None:
    """Apply an operator-controlled secret rotation without restarting the process."""
    _read_session_secret.cache_clear()


def _b64(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).rstrip(b"=").decode("ascii")


def _unb64(value: str) -> bytes:
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


def get_actor_context(
    request: Request = None,
    session_cookie: str | None = Cookie(default=None, alias=_SESSION_COOKIE),
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
    authorization: str | None = Header(default=None),
) -> ActorContext:
    """Authenticate a request and return its enterprise identity context.

    Empty `settings.app_api_key` deliberately disables auth for local use and
    tests.  Local compatibility is explicit rather than anonymous: it receives
    a development-only system-admin actor and remains forbidden in production.
    """
    session_token = session_cookie if isinstance(session_cookie, str) else None
    if session_token and settings.users:
        try:
            secret = session_secret()
            claims = session_claims(session_token, secret)
            from app.dependencies import get_store

            root_store = get_store()
            is_active = getattr(root_store, "is_auth_session_active", None)
            if callable(is_active) and not is_active(str(claims["jti"])):
                raise ValueError("revoked session")
            actor = actor_from_session(session_token, settings.users, secret)
            return _authenticated_actor(actor, request)
        except (RuntimeError, ValueError):
            pass

    expected = settings.app_api_key
    try:
        credentials = settings.api_credentials
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail="服务认证配置不完整") from exc
    if not expected and not credentials and not settings.users:
        if settings.is_production:
            raise HTTPException(status_code=503, detail="服务认证配置不完整")
        return _authenticated_actor(ActorContext(
            actor_id="local-development",
            roles=frozenset({"system_admin"}),
            scopes=frozenset({"*"}),
            auth_method="development_auth_disabled",
            tenant_id="default",
            credential_id="development-auth-disabled",
        ), request)

    bearer = None
    if authorization and authorization.lower().startswith("bearer "):
        bearer = authorization[7:].strip()

    provided = x_api_key or bearer or ""
    provided_digest = hashlib.sha256(provided.encode("utf-8")).hexdigest()
    matched_credential = None
    for credential in credentials:
        if secrets.compare_digest(provided_digest, credential.key_sha256):
            matched_credential = credential

    expected_digest = hashlib.sha256(expected.encode("utf-8")).hexdigest() if expected else ""
    legacy_matches = bool(expected) and secrets.compare_digest(provided_digest, expected_digest)
    if matched_credential is not None:
        is_expired = (
            matched_credential.expires_at is not None
            and matched_credential.expires_at <= datetime.now(UTC)
        )
        if not matched_credential.revoked and not is_expired:
            return _authenticated_actor(ActorContext(
                actor_id=matched_credential.actor_id,
                roles=matched_credential.roles,
                scopes=matched_credential.scopes,
                auth_method="hashed_api_key",
                tenant_id=matched_credential.tenant_id,
                credential_id=matched_credential.credential_id,
            ), request)
        auth_attempts_total.labels(method="api_key", status="failure").inc()
        raise HTTPException(status_code=401, detail="未授权:缺少或无效的 API key")
    if legacy_matches:
        return _authenticated_actor(ActorContext(
            actor_id="legacy-api-key",
            roles=frozenset({"system_admin"}),
            scopes=frozenset({"*"}),
            auth_method="api_key",
            tenant_id="default",
            credential_id="legacy-api-key",
        ), request)
    if provided:
        auth_attempts_total.labels(method="api_key", status="failure").inc()
        raise HTTPException(status_code=401, detail="未授权:缺少或无效的 API key")
    if settings.users:
        auth_attempts_total.labels(method="session", status="failure").inc()
        raise HTTPException(status_code=401, detail="未登录或登录已过期")
    auth_attempts_total.labels(method="api_key", status="failure").inc()
    raise HTTPException(status_code=401, detail="未授权:缺少或无效的 API key")


def _authenticated_actor(actor: ActorContext, request: Request | None) -> ActorContext:
    if request is not None:
        request.state.tenant_id = actor.tenant_id
    method = "session" if actor.auth_method == "session" else "api_key"
    auth_attempts_total.labels(method=method, status="success").inc()
    return actor


def require_api_key(
    actor: ActorContext = Depends(get_actor_context),
) -> ActorContext:
    """Backward-compatible authentication dependency returning the caller."""
    return actor


def require_roles(*allowed_roles: str) -> Callable[..., ActorContext]:
    """Build a dependency that allows a caller having any listed role."""
    allowed = frozenset(role.strip() for role in allowed_roles if role.strip())
    if not allowed:
        raise ValueError("require_roles needs at least one role")

    def authorize(actor: ActorContext = Depends(get_actor_context)) -> ActorContext:
        if actor.roles.isdisjoint(allowed):
            raise HTTPException(status_code=403, detail="权限不足:当前角色不能执行此操作")
        return actor

    return authorize


def require_scopes(*required_scopes: str) -> Callable[..., ActorContext]:
    """Build a dependency requiring every listed scope; ``*`` is a wildcard."""
    required = frozenset(scope.strip() for scope in required_scopes if scope.strip())
    if not required:
        raise ValueError("require_scopes needs at least one scope")

    def authorize(actor: ActorContext = Depends(get_actor_context)) -> ActorContext:
        if "*" not in actor.scopes and not required.issubset(actor.scopes):
            raise HTTPException(status_code=403, detail="权限不足:缺少所需授权范围")
        return actor

    return authorize
