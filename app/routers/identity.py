"""Authenticated identity and capability discovery routes."""
from __future__ import annotations

from fastapi import APIRouter, Depends

from app.auth import ActorContext, get_actor_context
from app.identity import AuthMeResponse, build_auth_me_response


router = APIRouter()


@router.get("/auth/me", response_model=AuthMeResponse)
def auth_me(actor: ActorContext = Depends(get_actor_context)) -> AuthMeResponse:
    return build_auth_me_response(actor)
