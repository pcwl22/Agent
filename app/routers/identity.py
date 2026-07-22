"""Authenticated identity and capability discovery routes."""
from __future__ import annotations

import hashlib
import ipaddress
from functools import lru_cache

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, Field

from app.auth import (
    ActorContext,
    _SESSION_COOKIE,
    authenticate_user,
    create_session_token,
    get_actor_context,
    session_secret,
)
from app.config import settings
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
def login(payload: LoginRequest, request: Request, response: Response) -> AuthMeResponse:
    client_host = _login_client_ip(request)
    username_digest = hashlib.sha256(payload.username.strip().encode("utf-8")).hexdigest()
    limiter_key = f"{client_host}:{username_digest}"
    limiter_policy = {
        "max_failures": settings.login_rate_limit_failures,
        "window_seconds": settings.login_rate_limit_window_seconds,
        "block_seconds": settings.login_rate_limit_block_seconds,
    }
    retry_after = login_limiter.retry_after(limiter_key, **limiter_policy)
    if retry_after is not None:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="登录尝试过于频繁，请稍后重试",
            headers={"Retry-After": str(retry_after)},
        )
    user = authenticate_user(settings.users, payload.username, payload.password)
    if user is None:
        login_limiter.record_failure(limiter_key, **limiter_policy)
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="用户名或密码错误")
    login_limiter.record_success(limiter_key)
    actor = ActorContext(
        actor_id=user.actor_id,
        roles=user.roles,
        scopes=user.scopes,
        auth_method="session",
        tenant_id=user.tenant_id,
        credential_id=f"user:{user.username}",
    )
    response.set_cookie(
        _SESSION_COOKIE,
        create_session_token(
            user.username,
            session_secret(),
            ttl_seconds=settings.app_session_ttl_seconds,
        ),
        max_age=settings.app_session_ttl_seconds,
        httponly=True,
        secure=settings.is_production,
        samesite="lax",
        path="/",
    )
    return build_auth_me_response(actor)


@router.post("/auth/logout")
def logout(response: Response) -> dict[str, bool]:
    response.delete_cookie(_SESSION_COOKIE, path="/")
    return {"ok": True}


@router.get("/auth/me", response_model=AuthMeResponse)
def auth_me(actor: ActorContext = Depends(get_actor_context)) -> AuthMeResponse:
    return build_auth_me_response(actor)
