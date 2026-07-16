"""Authenticated identity and capability discovery routes."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Response, status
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


router = APIRouter()


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=128)
    password: str = Field(min_length=1, max_length=512)


@router.post("/auth/login", response_model=AuthMeResponse)
def login(payload: LoginRequest, response: Response) -> AuthMeResponse:
    user = authenticate_user(settings.users, payload.username, payload.password)
    if user is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="用户名或密码错误")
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
