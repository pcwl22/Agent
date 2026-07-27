"""Request-scoped correlation context shared by logs and audit records."""
from __future__ import annotations

from contextvars import ContextVar, Token
from dataclasses import dataclass
import re
from uuid import uuid4


_REQUEST_ID_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}")


@dataclass(frozen=True, slots=True)
class RequestContext:
    request_id: str
    method: str
    path: str


_current: ContextVar[RequestContext | None] = ContextVar(
    "contract_agent_request_context",
    default=None,
)


def resolve_request_id(value: str | None) -> str:
    """Accept a bounded safe ID from a trusted proxy or generate a UUID."""
    candidate = value.strip() if isinstance(value, str) else ""
    if candidate and _REQUEST_ID_PATTERN.fullmatch(candidate):
        return candidate
    return uuid4().hex


def set_request_context(context: RequestContext) -> Token[RequestContext | None]:
    return _current.set(context)


def reset_request_context(token: Token[RequestContext | None]) -> None:
    _current.reset(token)


def get_request_context() -> RequestContext | None:
    return _current.get()


def get_request_id(default: str = "-") -> str:
    context = get_request_context()
    return context.request_id if context else default
