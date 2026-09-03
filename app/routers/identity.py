"""Authenticated identity and capability discovery routes."""
from __future__ import annotations

import hashlib
import ipaddress
from functools import lru_cache
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, Field

from app.auth import (
    ActorContext,
    _SESSION_COOKIE,
    authenticate_user,
    create_session_token,
    get_actor_context,
    session_claims,
    session_secret,
)
from app.config import settings
from app.dependencies import get_store
from app.metrics import auth_attempts_total, rate_limit_blocks_total
from app.identity import AuthMeResponse, build_auth_me_response
from app.login_rate_limit import LoginRateLimiter


router = APIRouter()
login_limiter = LoginRateLimiter()


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=128)
    password: str = Field(min_length=1, max_length=512)


@lru_cache(maxsize=16)
def _trusted_proxy_networks(value: str) -> tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...]:
    return tuple(
        ipaddress.ip_network(item.strip(), strict=False)
        for item in value.split(",")
        if item.strip()
    )


def _login_client_ip(request: Request) -> str:
    """Return a client IP without trusting spoofed forwarding headers."""
    peer = request.client.host if request.client else "unknown"
    try:
        peer_address = ipaddress.ip_address(peer)
    except ValueError:
        return peer
    networks = _trusted_proxy_networks(settings.trusted_proxy_networks)
    if not any(peer_address in network for network in networks):
        return peer

    forwarded = request.headers.get("x-forwarded-for", "")
    chain: list[ipaddress.IPv4Address | ipaddress.IPv6Address] = []
    for item in forwarded.split(","):
        try:
            chain.append(ipaddress.ip_address(item.strip()))
        except ValueError:
            continue
    if not chain:
        return peer
    for address in reversed(chain):
        if not any(address in network for network in networks):
            return str(address)
    return str(chain[0])


@router.post("/auth/login", response_model=AuthMeResponse)
def login(
    payload: LoginRequest,
    request: Request,
    response: Response,
    root_store: Any = Depends(get_store),
) -> AuthMeResponse:
    client_host = _login_client_ip(request)
    username_digest = hashlib.sha256(payload.username.strip().encode("utf-8")).hexdigest()
    account_policy = {
        "max_failures": settings.login_rate_limit_failures,
        "window_seconds": settings.login_rate_limit_window_seconds,
        "block_seconds": settings.login_rate_limit_block_seconds,
    }
    ip_policy = {
        **account_policy,
        "max_failures": settings.login_rate_limit_ip_failures,
    }
    limiter_budgets = (
        (f"ip:{client_host}", ip_policy),
        (f"account:{username_digest}", account_policy),
    )
    shared_retry = getattr(root_store, "login_rate_limit_retry_after", None)
    shared_failure = getattr(root_store, "login_rate_limit_record_failure", None)
    shared_success = getattr(root_store, "login_rate_limit_record_success", None)
    shared_limiter = all(callable(item) for item in (shared_retry, shared_failure, shared_success))
    try:
        retry_values = [
            (
                shared_retry(key, window_seconds=policy["window_seconds"])
                if shared_limiter
                else login_limiter.retry_after(key, **policy)
            )
            for key, policy in limiter_budgets
        ]
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="登录限流存储不可用",
        ) from exc
    retry_after = max((value for value in retry_values if value is not None), default=None)
    if retry_after is not None:
        rate_limit_blocks_total.labels(limiter_type="login").inc()
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="登录尝试过于频繁，请稍后重试",
            headers={"Retry-After": str(retry_after)},
        )
    user = authenticate_user(settings.users, payload.username, payload.password)
    if user is None:
        auth_attempts_total.labels(method="login", status="failure").inc()
        try:
            for key, policy in limiter_budgets:
                if shared_limiter:
                    shared_failure(key, **policy)
                else:
                    login_limiter.record_failure(key, **policy)
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="登录限流存储不可用",
            ) from exc
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="用户名或密码错误")
    try:
        for key, _policy in limiter_budgets:
            if shared_limiter:
                shared_success(key)
            else:
                login_limiter.record_success(key)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="登录限流存储不可用",
        ) from exc
    auth_attempts_total.labels(method="login", status="success").inc()
    actor = ActorContext(
        actor_id=user.actor_id,
        roles=user.roles,
        scopes=user.scopes,
        auth_method="session",
        tenant_id=user.tenant_id,
        credential_id=f"user:{user.username}",
    )
    token = create_session_token(
        user.username,
        session_secret(),
        ttl_seconds=settings.app_session_ttl_seconds,
    )
    claims = session_claims(token, session_secret())
    create_auth_session = getattr(root_store, "create_auth_session", None)
    if callable(create_auth_session):
        create_auth_session(str(claims["jti"]), user.username, int(claims["exp"]))
    response.set_cookie(
        _SESSION_COOKIE,
        token,
        max_age=settings.app_session_ttl_seconds,
        httponly=True,
        secure=settings.is_production,
        samesite="lax",
        path="/",
    )
    return build_auth_me_response(actor)


@router.post("/auth/logout")
def logout(
    request: Request,
    response: Response,
    root_store: Any = Depends(get_store),
) -> dict[str, bool]:
    token = request.cookies.get(_SESSION_COOKIE)
    revoke_auth_session = getattr(root_store, "revoke_auth_session", None)
    if token and callable(revoke_auth_session):
        try:
            claims = session_claims(token, session_secret())
            revoke_auth_session(str(claims["jti"]))
        except (RuntimeError, ValueError):
            pass
    response.delete_cookie(_SESSION_COOKIE, path="/")
    return {"ok": True}


@router.get("/auth/me", response_model=AuthMeResponse)
def auth_me(actor: ActorContext = Depends(get_actor_context)) -> AuthMeResponse:
    return build_auth_me_response(actor)
