"""Bounded document extraction with an optional scanned-PDF OCR fallback."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from app import parser
from app.config import settings
from app.logger import get_logger


logger = get_logger(__name__)


def extract_document_text(path: str, filename: str) -> str:
    data = Path(path).read_bytes()
    text = parser.extract_text_from_bytes(data, filename)
    if text.strip() or not settings.ocr_enabled or Path(filename).suffix.lower() != ".pdf":
        return text
    try:
        completed = subprocess.run(
            [sys.executable, "-m", "app.tools.ocr_worker"],
            input=data, capture_output=True,
            timeout=settings.ocr_timeout_seconds,
            check=False,
        )
    except subprocess.TimeoutExpired:
        logger.warning("PDF OCR timed out")
        return ""
    if completed.returncode:
        logger.warning("PDF OCR unavailable or failed: exit=%s", completed.returncode)
        return ""
    try:
        result = completed.stdout.decode("utf-8")
    except UnicodeDecodeError:
        return ""
    return result[:settings.max_extracted_chars]
