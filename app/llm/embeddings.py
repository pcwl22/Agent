"""LlamaIndex embedding adapter for the knowledge index."""
from __future__ import annotations

from app.config import settings


def create_embeddings():
    if not settings.embedding_api_key or not settings.embedding_model:
        raise RuntimeError("Embedding API is not configured")
    from security.nltk_backport import verify_installation
    verify_installation()
    from llama_index.embeddings.openai_like import OpenAILikeEmbedding

    return OpenAILikeEmbedding(
        model_name=settings.embedding_model,
        api_key=settings.embedding_api_key,
        api_base=settings.embedding_base_url or "https://api.openai.com/v1",
        embed_batch_size=10,
    )
