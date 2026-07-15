"""Provision one PostgreSQL tenant before issuing credentials for it."""
from __future__ import annotations

import argparse
import os
import re
from collections.abc import Sequence


_TENANT_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")


def normalize_tenant_id(value: str) -> str:
    tenant_id = value.strip()
    if not _TENANT_ID.fullmatch(tenant_id):
        raise ValueError(
            "tenant_id must be 1-64 characters using letters, digits, dot, underscore, or hyphen"
        )
    return tenant_id


def provision_tenant(database_url: str, tenant_id: str, display_name: str) -> bool:
    """Create a tenant idempotently; return True only for a new row."""
    if not database_url.strip():
        raise ValueError("DATABASE_URL is required")
    tenant_id = normalize_tenant_id(tenant_id)
    display_name = display_name.strip()
    if not display_name:
        raise ValueError("display_name must be non-empty")
    import psycopg

    with psycopg.connect(database_url) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO tenants (tenant_id, display_name)
                VALUES (%s, %s)
                ON CONFLICT (tenant_id) DO NOTHING
                RETURNING tenant_id
                """,
                (tenant_id, display_name),
            )
            return cur.fetchone() is not None


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Provision a contract-agent tenant")
    parser.add_argument("--tenant-id", required=True)
    parser.add_argument("--display-name", required=True)
    parser.add_argument("--database-url", default=os.getenv("DATABASE_URL", ""))
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        created = provision_tenant(args.database_url, args.tenant_id, args.display_name)
    except ValueError as exc:
        print(f"tenant provisioning failed: {exc}")
        return 2
    except Exception as exc:  # noqa: BLE001 - CLI boundary; never print connection secrets
        print(f"tenant provisioning failed: {type(exc).__name__}")
        return 2
    print(f"tenant {'created' if created else 'already exists'}: {args.tenant_id}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
