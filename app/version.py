"""Single application version source used by API and container builds."""
from __future__ import annotations

import os
from pathlib import Path


def current_version() -> str:
    configured = os.getenv("APP_VERSION", "").strip()
    if configured:
        return configured
    version_file = Path(__file__).resolve().parents[1] / "VERSION"
    try:
        value = version_file.read_text(encoding="utf-8").strip()
    except OSError:
        value = ""
    return value or "0.0.0-dev"
