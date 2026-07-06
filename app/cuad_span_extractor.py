"""Model-based span extraction for CUAD-style clause categories."""
from __future__ import annotations

import json
import math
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


class LocalCUADSpanExtractor:
    """Extract CUAD answer spans with a local Hugging Face QA model."""

    def __init__(
        self,
        model_name: str | None = None,
        device: str | None = None,
        enabled: bool = True,
        no_answer_margin: float | None = None,
    ) -> None:
        self.model_name = model_name or settings.span_extraction_local_model
        self.device_setting = device or settings.span_extraction_device
        self.enabled = enabled
        self.no_answer_margin = (
            settings.span_extraction_no_answer_margin
            if no_answer_margin is None
            else no_answer_margin
        )
        self._tokenizer = None
        self._model = None
        self._device = None

    def extract(
        self,
        *,
        context: str,
        category: str,
        question: str,
        max_context_chars: int = 24000,
    ) -> CUADSpanExtraction:
        if not self.enabled:
            return CUADSpanExtraction(category=category, has_answer=False, spans=[])
        try:
            answer = self._extract_best_span(
                context=context[:max_context_chars],
                category=category,
                question=question,
            )
        except Exception as exc:  # noqa: BLE001
            logger.error("Local CUAD span extraction failed: %s", exc)
            return CUADSpanExtraction(category=category, has_answer=False, spans=[])
        if answer is None:
            return CUADSpanExtraction(category=category, has_answer=False, spans=[])
        return CUADSpanExtraction(
            category=category,
            has_answer=True,
            spans=[
                CUADSpan(
                    text=answer["text"],
                    answer_start=answer["start"],
                    answer_end=answer["end"],
                    confidence=answer["confidence"],
                    rationale="本地 CUAD 问答模型抽取的最高置信证据片段。",
                )
            ],
        )

    def _load(self):
        if self._model is not None and self._tokenizer is not None:
            return self._tokenizer, self._model, self._device
        try:
            import torch
            from transformers import AutoModelForQuestionAnswering, AutoTokenizer
        except ModuleNotFoundError as exc:
            raise RuntimeError(
                "Local span extraction requires torch and transformers. "
                "Install requirements and GPU torch before enabling local provider."
            ) from exc

        if self.device_setting == "auto":
            device = "cuda" if torch.cuda.is_available() else "cpu"
        else:
            device = self.device_setting
        tokenizer = AutoTokenizer.from_pretrained(
            self.model_name,
            local_files_only=settings.span_extraction_local_files_only,
        )
        model = AutoModelForQuestionAnswering.from_pretrained(
            self.model_name,
            local_files_only=settings.span_extraction_local_files_only,
        )
        model.to(device)
        model.eval()
        self._tokenizer = tokenizer
        self._model = model
        self._device = device
        logger.info("Local CUAD span model loaded: %s on %s", self.model_name, device)
        return tokenizer, model, device

    def _extract_best_span(
        self,
        *,
        context: str,
        category: str,
        question: str,
    ) -> dict[str, Any] | None:
        import torch

        tokenizer, model, device = self._load()
        prompt = f"{category}. {question}"
        encoded = tokenizer(
            prompt,
            context,
            return_tensors="pt",
            truncation="only_second",
            max_length=384,
            stride=128,
            return_overflowing_tokens=True,
            return_offsets_mapping=True,
            padding=True,
        )
        offset_mapping = encoded.pop("offset_mapping")
        encoded.pop("overflow_to_sample_mapping", None)
        sequence_ids = [encoded.sequence_ids(i) for i in range(offset_mapping.shape[0])]
        inputs = {key: value.to(device) for key, value in encoded.items()}

        with torch.no_grad():
            outputs = model(**inputs)

        best: dict[str, Any] | None = None
        for feature_index, offsets in enumerate(offset_mapping.tolist()):
            start_logits = outputs.start_logits[feature_index].detach().cpu()
            end_logits = outputs.end_logits[feature_index].detach().cpu()
            seq = sequence_ids[feature_index]
            cls_score = float(start_logits[0] + end_logits[0])

            context_positions = [
                idx
                for idx, seq_id in enumerate(seq)
                if seq_id == 1 and offsets[idx][1] > offsets[idx][0]
            ]
            for start_idx in _top_indices(start_logits, context_positions, limit=12):
                for end_idx in _top_indices(end_logits, context_positions, limit=12):
                    if end_idx < start_idx or end_idx - start_idx > 80:
                        continue
                    start_char = offsets[start_idx][0]
                    end_char = offsets[end_idx][1]
                    if end_char <= start_char:
                        continue
                    text = context[start_char:end_char].strip()
                    if not text:
                        continue
                    score = float(start_logits[start_idx] + end_logits[end_idx])
                    candidate = {
                        "text": text,
                        "start": start_char,
                        "end": end_char,
                        "score": score,
                        "cls_score": cls_score,
                        "confidence": _score_to_confidence(score - cls_score),
                    }
                    if best is None or candidate["score"] > best["score"]:
                        best = candidate

        if best is None:
            return None
        if best["score"] <= best["cls_score"] + self.no_answer_margin:
            return None
        return best


def build_span_extractor():
    """Create the configured Span extractor provider."""
    provider = settings.span_extraction_provider.lower().strip()
    if provider == "local":
        return LocalCUADSpanExtractor()
    return CUADSpanExtractor()


def span_extraction_health() -> dict[str, str | bool]:
    """Return a lightweight readiness signal for the configured span provider."""
    provider = settings.span_extraction_provider.lower().strip()
    if provider == "local":
        try:
            from transformers import AutoConfig, AutoTokenizer

            AutoConfig.from_pretrained(
                settings.span_extraction_local_model,
                local_files_only=settings.span_extraction_local_files_only,
            )
            AutoTokenizer.from_pretrained(
                settings.span_extraction_local_model,
                local_files_only=settings.span_extraction_local_files_only,
            )
            return {"available": True, "status": "ready", "error": ""}
        except Exception as exc:  # noqa: BLE001
            return {
                "available": False,
                "status": "model_unavailable",
                "error": str(exc),
            }
    if settings.deepseek_api_key:
        return {"available": True, "status": "api_ready", "error": ""}
    return {"available": False, "status": "api_key_missing", "error": ""}


def _top_indices(values, allowed: list[int], limit: int) -> list[int]:
    ranked = sorted(allowed, key=lambda idx: float(values[idx]), reverse=True)
    return ranked[:limit]


def _score_to_confidence(delta: float) -> float:
    return max(0.0, min(1.0, 1.0 / (1.0 + math.exp(-delta / 4.0))))
