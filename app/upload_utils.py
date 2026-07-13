"""Upload validation and persistence helpers."""
from __future__ import annotations

import hashlib
import io
import re
import tempfile
import zipfile
from dataclasses import dataclass
from pathlib import Path

from fastapi import HTTPException, UploadFile

from app.config import settings

ALLOWED_EXT = {".pdf", ".docx", ".txt"}
_UPLOAD_CHUNK_BYTES = 1024 * 1024
_DOCX_REQUIRED_ENTRIES = {"[Content_Types].xml", "word/document.xml"}
_DOCX_MAX_UNCOMPRESSED_BYTES = 100 * 1024 * 1024


@dataclass(frozen=True)
class UploadedContract:
    filename: str
    data: bytes
    ext: str


async def read_contract_upload(file: UploadFile) -> UploadedContract:
    """Read and validate an uploaded contract.

    The API currently needs bytes for parser/agent entrypoints, but validation is
    centralized here so sync and async review paths cannot drift.
    """
    filename = _safe_filename(file.filename or "contract")
    ext = Path(filename).suffix.lower()
    if ext not in ALLOWED_EXT:
        raise HTTPException(
            status_code=400,
            detail=f"不支持的文件类型 {ext};支持:{', '.join(sorted(ALLOWED_EXT))}",
        )

    max_bytes = max(0, settings.max_upload_mb) * 1024 * 1024
    payload = bytearray()
    while True:
        remaining = max_bytes - len(payload)
        read_size = min(_UPLOAD_CHUNK_BYTES, max(1, remaining + 1))
        chunk = await file.read(read_size)
        if not chunk:
            break
        payload.extend(chunk)
        if len(payload) > max_bytes:
            size_mb = len(payload) / (1024 * 1024)
            raise HTTPException(
                status_code=413,
                detail=f"文件过大 ({size_mb:.1f}MB),上限 {settings.max_upload_mb}MB",
            )
    data = bytes(payload)
    if not data:
        raise HTTPException(status_code=400, detail="文件为空")

    _validate_content(ext, data, max_bytes=max_bytes)
    return UploadedContract(filename=filename, data=data, ext=ext)


def _safe_filename(filename: str) -> str:
    name = Path(filename).name
    name = re.sub(r"[\x00-\x1f\x7f]", "_", name).strip()
    return name or "contract"


def _validate_content(ext: str, data: bytes, *, max_bytes: int) -> None:
    if ext == ".pdf":
        if not data.startswith(b"%PDF-"):
            raise HTTPException(status_code=400, detail="文件内容不是有效的 PDF")
        return
    if ext == ".docx":
        _validate_docx(data, max_bytes=max_bytes)
        return
    if ext == ".txt" and b"\x00" in data:
        raise HTTPException(status_code=400, detail="TXT 文件包含二进制内容")


def _validate_docx(data: bytes, *, max_bytes: int) -> None:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            names = set(archive.namelist())
            if not _DOCX_REQUIRED_ENTRIES.issubset(names):
                raise HTTPException(status_code=400, detail="文件内容不是有效的 DOCX")
            expanded_limit = min(
                _DOCX_MAX_UNCOMPRESSED_BYTES,
                max(10 * 1024 * 1024, max_bytes * 20),
            )
            if sum(item.file_size for item in archive.infolist()) > expanded_limit:
                raise HTTPException(status_code=413, detail="DOCX 解压后内容过大")
    except zipfile.BadZipFile as exc:
        raise HTTPException(status_code=400, detail="文件内容不是有效的 DOCX") from exc


def job_payload_dir() -> Path:
    return Path(settings.report_store_dir) / "job_payloads"


def save_job_payload(
    job_id: str,
    filename: str,
    data: bytes,
    *,
    tenant_id: str = "default",
) -> Path:
    """Persist uploaded bytes so queued jobs can survive process restarts."""
    tenant_segment = _safe_tenant_segment(tenant_id)
    root = job_payload_dir() / tenant_segment
    root.mkdir(parents=True, exist_ok=True)
    ext = Path(filename).suffix.lower()
    safe_id = re.sub(r"[^A-Za-z0-9_.-]", "_", job_id).strip("._") or "job"
    target = root / f"{safe_id}{ext}"
    with tempfile.NamedTemporaryFile(
        "wb",
        dir=root,
        delete=False,
        prefix=f".{target.stem}.",
        suffix=".tmp",
    ) as tmp:
        tmp.write(data)
        tmp_path = Path(tmp.name)
    tmp_path.replace(target)
    return target


def _safe_tenant_segment(tenant_id: str) -> str:
    normalized = tenant_id.strip() if isinstance(tenant_id, str) else ""
    if not normalized:
        raise ValueError("tenant_id must be a non-empty string")
    safe = re.sub(r"[^A-Za-z0-9_.-]", "_", normalized).strip("._") or "tenant"
    if safe != normalized:
        digest = hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:12]
        safe = f"{safe[:48]}-{digest}"
    return safe


def read_job_payload(path: str | Path) -> bytes:
    return Path(path).read_bytes()


def delete_job_payload(path: str | Path | None) -> None:
    if not path:
        return
    Path(path).unlink(missing_ok=True)
