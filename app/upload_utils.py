"""Upload validation and persistence helpers."""
from __future__ import annotations

import re
import tempfile
from dataclasses import dataclass
from pathlib import Path

from fastapi import HTTPException, UploadFile

from app.config import settings

ALLOWED_EXT = {".pdf", ".docx", ".doc", ".txt"}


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
    filename = file.filename or "contract"
    ext = Path(filename).suffix.lower()
    if ext not in ALLOWED_EXT:
        raise HTTPException(
            status_code=400,
            detail=f"不支持的文件类型 {ext};支持:{', '.join(sorted(ALLOWED_EXT))}",
        )

    data = await file.read()
    if not data:
        raise HTTPException(status_code=400, detail="文件为空")

    size_mb = len(data) / (1024 * 1024)
    if size_mb > settings.max_upload_mb:
        raise HTTPException(
            status_code=413,
            detail=f"文件过大 ({size_mb:.1f}MB),上限 {settings.max_upload_mb}MB",
        )
    return UploadedContract(filename=filename, data=data, ext=ext)


def job_payload_dir() -> Path:
    return Path(settings.report_store_dir) / "job_payloads"


def save_job_payload(job_id: str, filename: str, data: bytes) -> Path:
    """Persist uploaded bytes so queued jobs can survive process restarts."""
    root = job_payload_dir()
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


def read_job_payload(path: str | Path) -> bytes:
    return Path(path).read_bytes()


def delete_job_payload(path: str | Path | None) -> None:
    if not path:
        return
    Path(path).unlink(missing_ok=True)
