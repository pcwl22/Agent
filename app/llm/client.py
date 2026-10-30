"""The only application boundary that calls a chat model."""
from __future__ import annotations

from dataclasses import dataclass
from threading import Lock
import time
from typing import Any, TypeVar
from urllib.parse import urlparse

from langchain_core.messages import BaseMessage
from langchain_openai import ChatOpenAI
from pydantic import BaseModel, SecretStr, ValidationError

from app.config import settings
from app.llm.concurrency import PROCESS_LLM_CONCURRENCY_LIMITER
from app.llm.prompt import load_prompt
from app.metrics import llm_call_duration_seconds, llm_calls_total, llm_tokens_total


OutputT = TypeVar("OutputT", bound=BaseModel)


@dataclass(frozen=True)
class StructuredReply:
    parsed: BaseModel | None
    error: str | None
    raw_text: str
    prompt_tokens: int = 0
    completion_tokens: int = 0


class LLMClient:
    """Provider-neutral structured chat interface with a narrow test seam."""

    def __init__(self, model: Any | None = None, *, tenant_id: str = "default") -> None:
        self._model = model
        self._model_lock = Lock()
        self._tenant_id = tenant_id

    def _get_model(self) -> Any:
        if self._model is None:
            with self._model_lock:
                if self._model is None:
                    base_url = settings.effective_llm_base_url
                    token_limit = (
                        {"max_completion_tokens": settings.llm_max_output_tokens}
                        if urlparse(base_url).hostname == "api.openai.com"
                        else {"extra_body": {"max_tokens": settings.llm_max_output_tokens}}
                    )
                    self._model = ChatOpenAI(
                        model=settings.effective_llm_model,
                        api_key=SecretStr(settings.effective_llm_api_key),
                        base_url=base_url,
                        temperature=0.1,
                        timeout=settings.llm_timeout,
                        max_retries=settings.llm_transport_retries,
                        **token_limit,
                    )
        return self._model

    def invoke_structured(
        self, prompt_id: str, variables: dict[str, Any], schema: type[OutputT]
    ) -> StructuredReply:
        started = time.perf_counter()
        model_name = settings.effective_llm_model
        status = "error"
        reply: StructuredReply | None = None
        try:
            with PROCESS_LLM_CONCURRENCY_LIMITER.slot(self._tenant_id):
                reply = self.invoke_messages(load_prompt(prompt_id).render(variables), schema)
            status = "success" if reply.parsed is not None else "invalid"
            return reply
        finally:
            llm_calls_total.labels(
                tenant_id=self._tenant_id, model=model_name, status=status
            ).inc()
            llm_call_duration_seconds.labels(
                tenant_id=self._tenant_id, model=model_name
            ).observe(time.perf_counter() - started)
            if reply is not None:
                if reply.prompt_tokens:
                    llm_tokens_total.labels(
                        tenant_id=self._tenant_id, model=model_name, token_type="prompt"
                    ).inc(reply.prompt_tokens)
                if reply.completion_tokens:
                    llm_tokens_total.labels(
                        tenant_id=self._tenant_id, model=model_name, token_type="completion"
                    ).inc(reply.completion_tokens)

    def invoke_messages(
        self, messages: list[BaseMessage] | list[dict[str, str]], schema: type[OutputT]
    ) -> StructuredReply:
        chain = self._get_model().with_structured_output(
            schema, method="json_mode", include_raw=True
        )
        result = chain.invoke(messages)
        raw = result.get("raw")
        raw_text = str(getattr(raw, "content", "") or "")
        usage = getattr(raw, "usage_metadata", None) or {}
        parsed = result.get("parsed")
        error = result.get("parsing_error")
        if parsed is not None and not isinstance(parsed, schema):
            try:
                parsed = schema.model_validate(parsed)
            except ValidationError as exc:
                parsed = None
                error = exc
        return StructuredReply(
            parsed=parsed,
            error=str(error) if error else None,
            raw_text=raw_text,
            prompt_tokens=int(usage.get("input_tokens", 0) or 0),
            completion_tokens=int(usage.get("output_tokens", 0) or 0),
        )
