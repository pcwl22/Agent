"""Chunk and idempotently index section-aware knowledge documents."""
from __future__ import annotations

import hashlib
from collections import defaultdict
from pathlib import Path
from typing import Any

from app.rag.loader import load_documents
from app.rag.vector_store import KnowledgeChunk, VectorStore


def ingest_directory(
    root: str | Path, *, tenant_id: str, categories: dict[str, str],
    embedder: Any, store: VectorStore, source_rules: dict[str, list[str]] | None = None,
) -> int:
    from security.nltk_backport import verify_installation
    verify_installation()
    from llama_index.core.node_parser import SentenceSplitter

    documents = load_documents(
        root, tenant_id=tenant_id, categories=categories, source_rules=source_rules
    )
    grouped: dict[str, list[Any]] = defaultdict(list)
    root_path = Path(root).resolve()
    for path in root_path.rglob("*"):
        if path.is_file() and path.suffix.lower() in {".md", ".pdf", ".docx"} and path.resolve().is_relative_to(root_path):
            grouped[path.relative_to(root_path).as_posix()] = []
    for document in documents:
        grouped[str(document.metadata["source"])].append(document)
    # Count Chinese characters directly and avoid a network-fetched tokenizer.
    splitter = SentenceSplitter(chunk_size=512, chunk_overlap=64, tokenizer=lambda text: [ord(char) for char in text])
    count = 0
    for source, source_documents in grouped.items():
        source_id = hashlib.sha256(f"{tenant_id}:{source}".encode("utf-8")).hexdigest()
        nodes = splitter.get_nodes_from_documents(source_documents)
        chunks = []
        for index, node in enumerate(nodes):
            text = node.get_content().strip()
            if not text:
                continue
            node_id = hashlib.sha256(f"{source_id}:{index}:{text}".encode("utf-8")).hexdigest()
            chunks.append(KnowledgeChunk(
                id=node_id, source_id=source_id, source=source,
                category=str(node.metadata["category"]),
                section=str(node.metadata["section"]),
                tenant_id=tenant_id, text=text,
                rule_ids=tuple(str(value) for value in node.metadata.get("rule_ids", [])),
            ))
        if not chunks:
            store.replace_source(source_id, [], [])
            continue
        vectors = embedder.get_text_embedding_batch([chunk.text for chunk in chunks])
        store.replace_source(source_id, chunks, vectors)
        count += len(chunks)
    return count
