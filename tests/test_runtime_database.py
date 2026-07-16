from __future__ import annotations

from pathlib import Path

from scripts.runtime_database import load_or_create_password, runtime_database_url


def test_runtime_database_url_escapes_credentials():
    url = runtime_database_url(
        user="contract agent",
        password="p@ss:/ word",
        host="db.internal",
        port=5544,
        database="contracts/main",
    )

    assert url == (
        "postgresql://contract%20agent:p%40ss%3A%2F%20word@"
        "db.internal:5544/contracts%2Fmain"
    )


def test_runtime_database_password_is_created_once(tmp_path: Path):
    password_file = tmp_path / "runtime-db-password"

    first = load_or_create_password(password_file)
    second = load_or_create_password(password_file)

    assert len(first) >= 32
    assert first == second
    assert password_file.read_text(encoding="utf-8").strip() == first
