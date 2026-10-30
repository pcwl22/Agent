"""Tenant-scoped knowledge search."""
from __future__ import annotations

from typing import Any

from app.config import settings
from app.llm.embeddings import create_embeddings
from app.rag.vector_store import KnowledgeHit, MilvusStore, VectorStore


class KnowledgeRetriever:
    def __init__(self, *, embedder: Any, store: VectorStore) -> None:
        self.embedder = embedder
        self.store = store

    @classmethod
    def from_settings(cls) -> "KnowledgeRetriever":
        if not settings.milvus_uri:
            raise RuntimeError("MILVUS_URI is not configured")
        return cls(
            embedder=create_embeddings(),
            store=MilvusStore(
                uri=settings.milvus_uri, token=settings.milvus_token,
                collection_name=settings.rag_collection_name,
            ),
        )

    def retrieve(
        self, query: str, *, tenant_id: str, categories: list[str] | tuple[str, ...],
        top_k: int = 3,
    ) -> list[KnowledgeHit]:
        if not tenant_id.strip():
            raise ValueError("tenant_id is required")
        if not 1 <= top_k <= 20:
            raise ValueError("top_k must be between 1 and 20")
        if not query.strip():
            return []
        if settings.llm_policy_for_tenant(tenant_id) != "allow_raw":
            raise RuntimeError("tenant external processing policy denies embeddings")
        category_values = tuple(dict.fromkeys([*categories, "通用"])) if categories else ()
        vector = self.embedder.get_query_embedding(query)
        hits = self.store.search(
            vector, allowed_tenants=(tenant_id, "global"),
            categories=category_values, top_k=top_k,
        )
        return [hit for hit in hits if hit.tenant_id in {tenant_id, "global"}
                and (not category_values or hit.category in category_values)][:top_k]
