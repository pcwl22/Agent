"""Small OpenAI-compatible chat transport for isolated offline experiments."""

from __future__ import annotations

import json
import math
import os
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from dotenv import dotenv_values


def retry_after_seconds(value: str | None) -> float | None:
    if not value:
        return None
    try:
        seconds = float(value)
    except ValueError:
        try:
            date = parsedate_to_datetime(value)
            if date.tzinfo is None:
                date = date.replace(tzinfo=timezone.utc)
            seconds = (date - datetime.now(timezone.utc)).total_seconds()
        except (ValueError, TypeError, OverflowError):
            return None
    return max(0.0, seconds) if math.isfinite(seconds) else None


class ProviderError(Exception):
    def __init__(
        self, code: str, *, retryable: bool = False, retry_after: float | None = None
    ):
        super().__init__(code)
        self.code = code
        self.retryable = retryable
        self.retry_after = retry_after


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # Never forward a credential to a redirected destination.
        return None


@dataclass(frozen=True)
class ProviderConfig:
    endpoint: str
    model: str
    api_key: str = field(repr=False)
    site: int | None = None

    @classmethod
    def from_env(
        cls,
        env_file: Path | None = None,
        *,
        model: str | None = None,
        site: int | None = None,
    ) -> ProviderConfig:
        values = {**(dotenv_values(env_file) if env_file else {}), **os.environ}
        if site is not None:
            if type(site) is not int or site < 1:
                raise ValueError("site must be a positive integer")
            prefix = f"网站{site}"
            base = (values.get(f"{prefix}_API_URL") or "").strip().rstrip("/")
            key = values.get(f"{prefix}_API_KEY")
            name = model or values.get(f"{prefix}_MODEL")
            if not key or not key.strip():
                raise ValueError(f"{prefix}_API_KEY is required")
            if not name or not name.strip():
                raise ValueError("--model or selected website MODEL is required")
        else:
            base = (
                (
                    values.get("LLM_BASE_URL")
                    or values.get("DEEPSEEK_BASE_URL")
                    or "https://api.deepseek.com"
                )
                .strip()
                .rstrip("/")
            )
            key = values.get("LLM_API_KEY") or values.get("DEEPSEEK_API_KEY")
            if not key or not key.strip():
                raise ValueError("LLM_API_KEY or DEEPSEEK_API_KEY is required")
            name = (
                model
                or values.get("LLM_MODEL")
                or values.get("DEEPSEEK_MODEL")
                or "deepseek-chat"
            )
        parsed = urlsplit(base)
        if (
            parsed.scheme != "https"
            or not parsed.hostname
            or parsed.username
            or parsed.password
            or parsed.query
            or parsed.fragment
        ):
            raise ValueError(
                "provider endpoint must be HTTPS without userinfo, query or fragment"
            )
        # Website profiles use the same root-or-/v1 convention as live probes.
        # Legacy generic BASE_URL values retain their existing path semantics.
        if site is not None and not parsed.path.rstrip("/").endswith("/v1"):
            base += "/v1"
        return cls(f"{base}/chat/completions", name.strip(), key.strip(), site)

    def public(self) -> dict:
        result = {"endpoint": self.endpoint, "requested_model": self.model}
        if self.site is not None:
            result["site"] = self.site
        return result


@dataclass(frozen=True)
class Completion:
    content: str
    model: str | None
    response_id: str | None
    finish_reason: str | None
    usage: dict | None


NATIVE_DIAGNOSTICS_VERSION = "native-rejection-structure/v1"


def native_rejection_structure(choice):
    """Closed vocabulary only: never retain response text, arguments or names."""
    message = choice["message"]
    content = message.get("content")
    calls = message.get("tool_calls")
    call = calls[0] if isinstance(calls, list) and len(calls) == 1 else None
    function = call.get("function") if isinstance(call, dict) else None
    structure = {
        "finish_is_tool_calls": choice.get("finish_reason") == "tool_calls",
        "content_is_empty": content in (None, ""),
        "calls_is_list": isinstance(calls, list),
        "call_count": len(calls) if isinstance(calls, list) else None,
        "call_is_object": isinstance(call, dict),
        "call_type_is_function": isinstance(call, dict)
        and call.get("type") == "function",
        "function_is_object": isinstance(function, dict),
        "function_name_matches": isinstance(function, dict)
        and function.get("name") == "submit_contract_action",
        "arguments_is_string": isinstance(function, dict)
        and isinstance(function.get("arguments"), str),
    }
    return {
        "version": NATIVE_DIAGNOSTICS_VERSION,
        "reasons": native_rejection_reasons(structure),
        "structure": structure,
    }


def native_rejection_reasons(structure):
    reasons = []
    for flag_name, reason in (
        ("finish_is_tool_calls", "FINISH_REASON"),
        ("content_is_empty", "MIXED_CONTENT"),
        ("calls_is_list", "CALLS_NOT_LIST"),
    ):
        if not structure[flag_name]:
            reasons.append(reason)
    if structure["calls_is_list"] and structure["call_count"] != 1:
        reasons.append("CALL_COUNT")
    if structure["call_count"] == 1:
        if not structure["call_is_object"]:
            reasons.append("CALL_NOT_OBJECT")
        else:
            if not structure["call_type_is_function"]:
                reasons.append("CALL_TYPE")
            if not structure["function_is_object"]:
                reasons.append("FUNCTION_NOT_OBJECT")
            else:
                if not structure["function_name_matches"]:
                    reasons.append("FUNCTION_NAME")
                if not structure["arguments_is_string"]:
                    reasons.append("ARGUMENTS_NOT_STRING")
    return reasons


class ChatProvider:
    def __init__(
        self,
        config: ProviderConfig,
        *,
        observer=None,
        response_format=None,
        action_schema=None,
        native_observer=None,
    ):
        self.config = config
        self.observer = observer
        # Default wire format stays unchanged; structured action experiments opt in.
        selected = (
            {"type": "json_object"} if response_format is None else response_format
        )
        try:
            selected = json.loads(json.dumps(selected, allow_nan=False))
        except (ValueError, TypeError):
            raise ValueError("invalid response format") from None
        if selected != {"type": "json_object"} and not (
            isinstance(selected, dict)
            and set(selected) == {"type", "json_schema"}
            and selected["type"] == "json_schema"
            and isinstance(selected["json_schema"], dict)
            and set(selected["json_schema"]) == {"name", "schema", "strict"}
            and isinstance(selected["json_schema"]["name"], str)
            and 1 <= len(selected["json_schema"]["name"]) <= 64
            and isinstance(selected["json_schema"]["schema"], dict)
            and selected["json_schema"]["strict"] is True
        ):
            raise ValueError("invalid response format")
        self._response_format = selected
        if action_schema is not None and response_format is not None:
            raise ValueError("action schema and response format are mutually exclusive")
        self._action_schema = None
        self.native_observer = native_observer
        if action_schema is not None:
            try:
                encoded = json.dumps(action_schema, allow_nan=False)
                if not isinstance(action_schema, dict) or len(encoded.encode()) > 65536:
                    raise ValueError("invalid action schema")
                self._action_schema = json.loads(encoded)
            except (ValueError, TypeError):
                raise ValueError("invalid action schema") from None

    def complete(
        self, messages: list[dict], *, timeout: float, max_output_tokens: int
    ) -> Completion:
        started = time.monotonic()
        phase = "awaiting_headers"

        def emit(event, **values):
            if self.observer is not None:
                try:
                    self.observer(
                        {
                            "event": event,
                            "elapsed_ms": round((time.monotonic() - started) * 1000, 3),
                            **values,
                        }
                    )
                except Exception:  # noqa: BLE001 - callback messages may contain secrets
                    raise RuntimeError("TRANSPORT_OBSERVER_FAILED") from None

        request = Request(
            self.config.endpoint,
            method="POST",
            headers={
                "Authorization": f"Bearer {self.config.api_key}",
                "Content-Type": "application/json",
                "Accept": "application/json",
                "User-Agent": "ContractEvidence-ModelDiscovery/1.0",
            },
            data=json.dumps(
                {
                    "model": self.config.model,
                    "messages": messages,
                    "temperature": 0,
                    **(
                        native_action_options(self._action_schema)
                        if self._action_schema is not None
                        else {"response_format": self._response_format}
                    ),
                    "max_tokens": max_output_tokens,
                    "stream": False,
                },
                ensure_ascii=False,
            ).encode("utf-8"),
        )
        try:
            emit("request_started")
            with build_opener(NoRedirect()).open(request, timeout=timeout) as response:
                emit("response_headers", http_status=getattr(response, "status", 200))
                phase = "reading_body"
                raw = response.read(2 * 1024 * 1024 + 1)
                emit("response_body", bytes_read=len(raw), body_scope="complete")
                if len(raw) > 2 * 1024 * 1024:
                    emit("failure", failed_phase=phase, error_code="RESPONSE_TOO_LARGE")
                    raise ProviderError("RESPONSE_TOO_LARGE")
        except HTTPError as exc:
            # Do not log server messages: proxies can echo credentials or submitted text.
            retry_after = (
                retry_after_seconds(exc.headers.get("Retry-After"))
                if exc.code == 429 and exc.headers
                else None
            )
            try:
                emit("response_headers", http_status=exc.code)
                phase = "reading_error_body" if exc.code == 400 else "http_error_status"
                raw_error = exc.read(4096) if exc.code == 400 else b""
                body = raw_error.decode("utf-8", errors="replace").lower()
                if exc.code == 400:
                    emit(
                        "response_body",
                        bytes_read=len(raw_error),
                        body_scope="error_excerpt",
                    )
            except TimeoutError:
                emit("failure", failed_phase=phase, error_code="TIMEOUT")
                raise ProviderError("TIMEOUT", retryable=True) from None
            except (URLError, OSError):
                emit("failure", failed_phase=phase, error_code="CONNECTION_ERROR")
                raise ProviderError("CONNECTION_ERROR", retryable=True) from None
            finally:
                exc.close()
            if exc.code == 400 and any(
                term in body for term in ("context", "maximum token", "too long")
            ):
                emit("failure", failed_phase=phase, error_code="CONTEXT_REJECTED")
                raise ProviderError("CONTEXT_REJECTED") from None
            emit("failure", failed_phase=phase, error_code=f"HTTP_{exc.code}")
            raise ProviderError(
                f"HTTP_{exc.code}",
                retryable=exc.code in {408, 429, 500, 502, 503, 504},
                retry_after=retry_after,
            ) from None
        except TimeoutError:
            emit("failure", failed_phase=phase, error_code="TIMEOUT")
            raise ProviderError("TIMEOUT", retryable=True) from None
        except (URLError, OSError):
            emit("failure", failed_phase=phase, error_code="CONNECTION_ERROR")
            raise ProviderError("CONNECTION_ERROR", retryable=True) from None
        try:
            phase = "decoding"
            data = json.loads(raw)
            choice = data["choices"][0]
            content = choice["message"].get("content")
            normalized_finish = None
            if self._action_schema is not None:
                # Only this explicitly requested function may carry a local action.
                # No native document tool is dispatched by the transport.
                if self.config.api_key in json.dumps(data, ensure_ascii=False):
                    raise ProviderError("CREDENTIAL_ECHO")
                calls = choice["message"].get("tool_calls")
                diagnostic = native_rejection_structure(choice)
                if diagnostic["reasons"]:
                    emit("native_rejected", **diagnostic)
                    raise ProviderError("NATIVE_ACTION_REJECTED")
                call = calls[0]
                function = call["function"]
                content = function["arguments"]
                if self.native_observer:
                    try:
                        self.native_observer(
                            {
                                "function_name": "submit_contract_action",
                                "arguments": content,
                                "wire_finish_reason": "tool_calls",
                                "normalized_finish_reason": "stop",
                                "tool_call_count": 1,
                            }
                        )
                    except Exception:  # noqa: BLE001 - observer messages may contain secrets
                        raise RuntimeError("TRANSPORT_OBSERVER_FAILED") from None
                normalized_finish = "stop"
            if not isinstance(content, str):
                raise TypeError("missing content")
            reply = Completion(
                content,
                data.get("model") if isinstance(data.get("model"), str) else None,
                data.get("id") if isinstance(data.get("id"), str) else None,
                normalized_finish or choice.get("finish_reason")
                if isinstance(choice.get("finish_reason"), str)
                else None,
                data.get("usage") if isinstance(data.get("usage"), dict) else None,
            )
            emit("decoded")
            return reply
        except ProviderError as exc:
            emit("failure", failed_phase=phase, error_code=exc.code)
            raise
        except (ValueError, KeyError, IndexError, TypeError, AttributeError):
            emit("failure", failed_phase=phase, error_code="INVALID_PROVIDER_RESPONSE")
            raise ProviderError("INVALID_PROVIDER_RESPONSE") from None


def native_action_options(schema):
    return {
        "tools": [
            {
                "type": "function",
                "function": {
                    "name": "submit_contract_action",
                    "description": "Submit exactly one local controller JSON action, without commentary. Decision citations contain exactly span_id and quote; source offsets are not decision fields. Tool request fields follow their own schema. Local validation and evidence checks remain mandatory.",
                    "parameters": schema,
                    "strict": True,
                },
            }
        ],
        "tool_choice": {
            "type": "function",
            "function": {"name": "submit_contract_action"},
        },
        "parallel_tool_calls": False,
    }
