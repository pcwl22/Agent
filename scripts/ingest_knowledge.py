"""Import knowledge with an explicit tenant scope; --dry-run performs no external calls."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from app.config import settings
from app.llm.embeddings import create_embeddings
from app.rag.indexer import ingest_directory
from app.rag.loader import load_documents
from app.rag.vector_store import MilvusStore


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", type=Path, default=Path("knowledge"))
    parser.add_argument("--tenant-id", required=True, help="Use global only for shared public knowledge")
    parser.add_argument("--manifest", type=Path, help="Defaults to <directory>/manifest.json")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    manifest_path = args.manifest or args.directory / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.exists() else {}
    categories = manifest.get("categories", {})
    source_rules = manifest.get("source_rules", {})
    if not isinstance(categories, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in categories.items()):
        parser.error("manifest categories must map source paths to category strings")
    if not isinstance(source_rules, dict) or not all(
        isinstance(k, str) and isinstance(v, list) and all(isinstance(rule, str) for rule in v)
        for k, v in source_rules.items()
    ):
        parser.error("manifest source_rules must map source paths to rule ID lists")
    if args.dry_run:
        documents = load_documents(args.directory, tenant_id=args.tenant_id, categories=categories, source_rules=source_rules)
        print(json.dumps({"dry_run": True, "tenant_id": args.tenant_id,
                          "documents": len(documents),
                          "sources": sorted({doc.metadata["source"] for doc in documents})}, ensure_ascii=False))
        return
    if settings.llm_policy_for_tenant(args.tenant_id) != "allow_raw":
        parser.error("tenant external processing policy denies knowledge embeddings")
    count = ingest_directory(
        args.directory, tenant_id=args.tenant_id, categories=categories, source_rules=source_rules,
        embedder=create_embeddings(), store=MilvusStore(
            uri=settings.milvus_uri, token=settings.milvus_token, collection_name=settings.rag_collection_name,
        ),
    )
    print(json.dumps({"tenant_id": args.tenant_id, "chunks": count}, ensure_ascii=False))


if __name__ == "__main__":
    main()
