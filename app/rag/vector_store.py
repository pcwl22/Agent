"""Small vector-store boundary; Milvus is replaceable by an in-memory test store."""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from llama_index.vector_stores.milvus import MilvusVectorStore


@dataclass(frozen=True)
class KnowledgeChunk:
    id: str
    source_id: str
    source: str
    category: str
    section: str
    tenant_id: str
    text: str
    rule_ids: tuple[str, ...] = ()


@dataclass(frozen=True)
class KnowledgeHit:
    id: str
    source: str
    category: str
    section: str
    tenant_id: str
    text: str
    score: float
    rule_ids: tuple[str, ...] = ()


class VectorStore(Protocol):
    def replace_source(
        self, source_id: str, chunks: list[KnowledgeChunk], vectors: list[list[float]]
    ) -> None: ...

    def search(
        self, vector: list[float], *, allowed_tenants: tuple[str, ...],
        categories: tuple[str, ...], top_k: int,
    ) -> list[KnowledgeHit]: ...


class MemoryVectorStore:
    """Deterministic in-memory store for tests and offline smoke checks."""

    def __init__(self) -> None:
        self._items: dict[str, tuple[KnowledgeChunk, list[float]]] = {}

    def replace_source(
        self, source_id: str, chunks: list[KnowledgeChunk], vectors: list[list[float]]
    ) -> None:
        if len(chunks) != len(vectors):
            raise ValueError("chunks and vectors must have the same length")
        if any(chunk.source_id != source_id for chunk in chunks):
            raise ValueError("source_id mismatch")
        self._items = {
            key: value for key, value in self._items.items() if value[0].source_id != source_id
        }
        self._items.update((chunk.id, (chunk, vector)) for chunk, vector in zip(chunks, vectors))

    def search(
        self, vector: list[float], *, allowed_tenants: tuple[str, ...],
        categories: tuple[str, ...], top_k: int,
    ) -> list[KnowledgeHit]:
        allowed = set(allowed_tenants)
        category_set = set(categories)
        hits = []
        for chunk, candidate in self._items.values():
            if chunk.tenant_id not in allowed:
                continue
            if category_set and chunk.category not in category_set:
                continue
            if len(candidate) != len(vector):
                continue
            denominator = math.sqrt(sum(x * x for x in vector)) * math.sqrt(
                sum(x * x for x in candidate)
            )
            score = sum(x * y for x, y in zip(vector, candidate)) / denominator if denominator else 0.0
            hits.append(KnowledgeHit(
                id=chunk.id, source=chunk.source, category=chunk.category,
                section=chunk.section, tenant_id=chunk.tenant_id,
                text=chunk.text, score=score, rule_ids=chunk.rule_ids,
            ))
        return sorted(hits, key=lambda hit: hit.score, reverse=True)[:top_k]


class MilvusStore:
    """LlamaIndex Milvus adapter with server-side and local tenant checks."""

    def __init__(self, *, uri: str, token: str = "", collection_name: str = "contract_knowledge") -> None:
        if not uri:
            raise ValueError("Milvus URI is required")
        from security.nltk_backport import verify_installation
        verify_installation()
        self.uri = uri
        self.token = token
        self.collection_name = collection_name
        self._store: MilvusVectorStore | None = None

    def _get_store(self, dimension: int):
        if self._store is None:
            from llama_index.vector_stores.milvus import MilvusVectorStore

            self._store = MilvusVectorStore(
                uri=self.uri, token=self.token, collection_name=self.collection_name,
                dim=dimension, overwrite=False, upsert_mode=True, use_async_client=False,
                similarity_metric="COSINE", consistency_level="Strong",
            )
        return self._store

    def replace_source(
        self, source_id: str, chunks: list[KnowledgeChunk], vectors: list[list[float]]
    ) -> None:
        if len(chunks) != len(vectors):
            raise ValueError("chunks and vectors must have the same length")
        if any(chunk.source_id != source_id for chunk in chunks):
            raise ValueError("source_id mismatch")
        from llama_index.core.schema import TextNode
        from llama_index.core.vector_stores import FilterOperator, MetadataFilter, MetadataFilters

        if not vectors:
            # A read connection discovers an existing collection without guessing its dimension.
            from pymilvus import MilvusClient
            client = MilvusClient(uri=self.uri, token=self.token)
            try:
                if client.has_collection(self.collection_name):
                    import json
                    client.delete(collection_name=self.collection_name,
                                  filter=f"source_id == {json.dumps(source_id)}")
            finally:
                client.close()
            return
        store = self._get_store(len(vectors[0]))
        nodes = [TextNode(
            id_=chunk.id, text=chunk.text, embedding=vector,
            metadata={
                "source_id": chunk.source_id, "source": chunk.source,
                "category": chunk.category, "section": chunk.section,
                "tenant_id": chunk.tenant_id,
                "rule_ids": list(chunk.rule_ids),
            },
        ) for chunk, vector in zip(chunks, vectors)]
        store.add(nodes)
        # Upsert first so a failed write preserves the previous source. Concurrent
        # ingestion of the same tenant/source must be serialized by the caller.
        store.delete_nodes(filters=MetadataFilters(filters=[
            MetadataFilter(key="source_id", value=source_id),
            MetadataFilter(key="id", value=[chunk.id for chunk in chunks], operator=FilterOperator.NIN),
        ]))

    def search(
        self, vector: list[float], *, allowed_tenants: tuple[str, ...],
        categories: tuple[str, ...], top_k: int,
    ) -> list[KnowledgeHit]:
        from llama_index.core.vector_stores import (
            FilterOperator, MetadataFilter, MetadataFilters, VectorStoreQuery,
        )

        if not allowed_tenants:
            return []
        filters: list[MetadataFilter | MetadataFilters] = [MetadataFilter(
            key="tenant_id", value=list(allowed_tenants), operator=FilterOperator.IN,
        )]
        if categories:
            filters.append(MetadataFilter(
                key="category", value=list(categories), operator=FilterOperator.IN,
            ))
        result = self._get_store(len(vector)).query(VectorStoreQuery(
            query_embedding=vector, similarity_top_k=top_k,
            filters=MetadataFilters(filters=filters),
        ))
        allowed = set(allowed_tenants)
        category_set = set(categories)
        hits = []
        for node, score in zip(result.nodes or [], result.similarities or []):
            metadata = node.metadata
            if metadata.get("tenant_id") not in allowed:
                continue
            if category_set and metadata.get("category") not in category_set:
                continue
            hits.append(KnowledgeHit(
                id=node.node_id, source=str(metadata.get("source") or ""),
                category=str(metadata.get("category") or ""),
                section=str(metadata.get("section") or ""),
                tenant_id=str(metadata["tenant_id"]), text=node.get_content(),
                score=float(score),
                rule_ids=tuple(str(value) for value in metadata.get("rule_ids", [])),
            ))
        return hits
