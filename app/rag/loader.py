"""Load local knowledge files into section-aware LlamaIndex documents."""
from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Any


_SUPPORTED = {".md", ".pdf", ".docx"}
_HEADING = re.compile(r"^\s*(?:#{1,6}\s+|第[一二三四五六七八九十百千0-9]+[条章节]\s*)")


def _sections(text: str, fallback: str) -> list[tuple[str, str]]:
    sections: list[tuple[str, str]] = []
    heading = fallback
    lines: list[str] = []
    for line in text.splitlines():
        if _HEADING.match(line) and lines:
            body = "\n".join(lines).strip()
            if body and any(item.strip() and not _HEADING.match(item) for item in lines):
                sections.append((heading, body))
            lines = []
            heading = line.strip().lstrip("# ")[:200] or fallback
        elif _HEADING.match(line):
            heading = line.strip().lstrip("# ")[:200] or fallback
        lines.append(line)
    body = "\n".join(lines).strip()
    if body and any(item.strip() and not _HEADING.match(item) for item in lines):
        sections.append((heading, body))
    return sections


def load_documents(
    root: str | Path, *, tenant_id: str = "global", categories: dict[str, str] | None = None,
    source_rules: dict[str, list[str]] | None = None,
) -> list[Any]:
    """Use SimpleDirectoryReader for PDF/DOCX/Markdown; never trust file metadata for tenant IDs."""
    from security.nltk_backport import verify_installation
    verify_installation()
    from llama_index.core import Document, SimpleDirectoryReader

    root_path = Path(root).resolve()
    if not root_path.is_dir():
        raise ValueError("knowledge root must be a directory")
    if not tenant_id.strip():
        raise ValueError("tenant_id is required")
    files = sorted(
        path for path in root_path.rglob("*")
        if path.is_file() and path.suffix.lower() in _SUPPORTED
        and path.resolve().is_relative_to(root_path)
    )
    if not files:
        return []
    category_map = categories or {}
    rule_map = source_rules or {}

    def metadata(filename: str) -> dict[str, Any]:
        source = Path(filename).resolve().relative_to(root_path).as_posix()
        return {
            "source": source,
            "category": category_map.get(source, "通用"),
            "tenant_id": tenant_id,
            "rule_ids": rule_map.get(source, []),
        }

    loaded = SimpleDirectoryReader(
        input_files=[str(path) for path in files],
        file_metadata=metadata, filename_as_id=True, raise_on_error=True,
    ).load_data()
    result = []
    for document in loaded:
        source = str(document.metadata["source"])
        for index, (section, body) in enumerate(_sections(document.get_content(), Path(source).stem)):
            metadata_values = {key: document.metadata[key] for key in ("source", "category", "tenant_id", "rule_ids")}
            metadata_values["section"] = section
            identity = f"{tenant_id}:{source}:{document.id_}:{index}"
            result.append(Document(
                id_=hashlib.sha256(identity.encode("utf-8")).hexdigest(),
                text=body, metadata=metadata_values,
            ))
    return result
