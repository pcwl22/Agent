"""Model-based span extraction for CUAD-style clause categories."""
from __future__ import annotations

import json
import re
from typing import Any, Protocol

from pydantic import BaseModel, Field, ValidationError, field_validator

from app.config import settings
from app.logger import get_logger

logger = get_logger(__name__)


class CUADSpan(BaseModel):
    """One extracted answer span for a CUAD category."""

    text: str
    answer_start: int = Field(default=-1)
    answer_end: int = Field(default=-1)
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    rationale: str = ""

    @field_validator("text")
    @classmethod
    def _text_must_not_be_blank(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("span text must not be blank")
        return value


class CUADSpanExtraction(BaseModel):
    """Structured model output for one CUAD question."""

    category: str
    has_answer: bool
    spans: list[CUADSpan] = Field(default_factory=list)


class _ChatClient(Protocol):
    chat: Any


SYSTEM_PROMPT = """You are a contract analysis model for CUAD-style span extraction.
Extract exact answer spans from the provided contract text for the requested CUAD category.

Rules:
1. Return only JSON.
2. Copy span text exactly from the contract text. Do not paraphrase.
3. If the category is absent, return has_answer=false and spans=[].
4. Prefer short complete clauses or sentence fragments that directly answer the question.
5. Include confidence from 0 to 1 and a short rationale.

Required JSON shape:
{
  "category": "category name",
  "has_answer": true,
  "spans": [
    {
      "text": "exact copied span",
      "confidence": 0.0,
      "rationale": "brief reason"
    }
  ]
}
"""

USER_PROMPT_TEMPLATE = """Category: {category}
Question: {question}
Category guidance: {category_hint}

Contract text:
{context}
"""

CUAD_CATEGORY_HINTS = {
    "Most Favored Nation": (
        "Look for clauses requiring terms, prices, fees, allocation, or treatment "
        "to be no less favorable than those offered to third parties or similar customers."
    ),
    "Price Restrictions": (
        "Look for limits on price changes, fee increases, CPI adjustments, caps, "
        "at-cost pricing, no markup, or resale price restrictions."
    ),
    "Non Compete": (
        "Look for restrictions on competing products, competitors, competitive business, "
        "or engaging in similar business activities."
    ),
}


class CUADSpanExtractor:
    """Extract CUAD answer spans with an OpenAI-compatible chat model."""

    def __init__(
        self,
        client: _ChatClient | None = None,
        model: str | None = None,
        enabled: bool | None = None,
    ) -> None:
        self._client = client
        self.model = model or settings.deepseek_model
        self.enabled = bool(settings.deepseek_api_key) if enabled is None else enabled

    def _get_client(self) -> _ChatClient:
        if self._client is None:
            from openai import OpenAI

            self._client = OpenAI(
                api_key=settings.deepseek_api_key,
                base_url=settings.deepseek_base_url,
                timeout=settings.llm_timeout,
            )
        return self._client

    def extract(
        self,
        *,
        context: str,
        category: str,
        question: str,
        max_context_chars: int = 24000,
    ) -> CUADSpanExtraction:
        """Run model extraction and normalize spans back to context offsets."""
        if not self.enabled:
            return CUADSpanExtraction(category=category, has_answer=False, spans=[])

        clipped_context = context[:max_context_chars]
        messages = [
            {"role": "system", "content": SYSTEM_PROMPT},
            {
                "role": "user",
                "content": USER_PROMPT_TEMPLATE.format(
                    category=category,
                    question=question,
                    category_hint=CUAD_CATEGORY_HINTS.get(category, "Use the CUAD category name and question."),
                    context=clipped_context,
                ),
            },
        ]
        try:
            raw = self._call_model(messages)
        except Exception as exc:
            logger.error("CUAD span extraction model call failed: %s", exc)
            return CUADSpanExtraction(category=category, has_answer=False, spans=[])
        extraction = self._parse(raw, category)
        return self._with_offsets(extraction, clipped_context)

    def _call_model(self, messages: list[dict[str, str]]) -> str:
        client = self._get_client()
        response = client.chat.completions.create(
            model=self.model,
            messages=messages,
            temperature=0,
            response_format={"type": "json_object"},
        )
        return response.choices[0].message.content or "{}"

    @staticmethod
    def _parse(raw: str, fallback_category: str) -> CUADSpanExtraction:
        try:
            data = json.loads(raw)
            if not data.get("category"):
                data["category"] = fallback_category
            return CUADSpanExtraction.model_validate(data)
        except (json.JSONDecodeError, ValidationError) as exc:
            logger.warning("CUAD span extraction output validation failed: %s", exc)
            return CUADSpanExtraction(
                category=fallback_category,
                has_answer=False,
                spans=[],
            )

    @staticmethod
    def _with_offsets(
        extraction: CUADSpanExtraction,
        context: str,
    ) -> CUADSpanExtraction:
        spans: list[CUADSpan] = []
        cursor = 0
        for span in extraction.spans:
            start, end = _find_span_offsets(context, span.text, cursor)
            if start < 0:
                logger.info("Dropping span not found in context: %s", span.text[:80])
                continue
            spans.append(
                span.model_copy(
                    update={"answer_start": start, "answer_end": end}
                )
            )
            cursor = end
        return CUADSpanExtraction(
            category=extraction.category,
            has_answer=bool(spans),
            spans=spans,
        )


def _find_span_offsets(context: str, quote: str, cursor: int = 0) -> tuple[int, int]:
    start = context.find(quote, cursor)
    if start >= 0:
        return start, start + len(quote)
    start = context.find(quote)
    if start >= 0:
        return start, start + len(quote)

    # CUAD text often contains layout-derived spacing. Accept model quotes that
    # preserve words and punctuation but normalize whitespace.
    parts = [re.escape(part) for part in re.split(r"\s+", quote.strip()) if part]
    if not parts:
        return -1, -1
    pattern = r"\s+".join(parts)
    match = re.search(pattern, context[cursor:], flags=re.IGNORECASE)
    if match:
        start = cursor + match.start()
        return start, cursor + match.end()
    match = re.search(pattern, context, flags=re.IGNORECASE)
    if match:
        return match.start(), match.end()
    return -1, -1
