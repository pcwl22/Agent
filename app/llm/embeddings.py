"""Embedding adapter reserved for the knowledge index in Phase 3."""
from __future__ import annotations

from langchain_openai import OpenAIEmbeddings
from pydantic import SecretStr

from app.config import settings


def create_embeddings() -> OpenAIEmbeddings:
    if not settings.embedding_api_key or not settings.embedding_model:
        raise RuntimeError("Embedding API is not configured")
    return OpenAIEmbeddings(
        model=settings.embedding_model,
        api_key=SecretStr(settings.embedding_api_key),
        base_url=settings.embedding_base_url or None,
    )
