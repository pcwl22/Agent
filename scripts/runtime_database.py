"""Provision and consume the restricted PostgreSQL application login."""
from __future__ import annotations

import argparse
import os
import secrets
from pathlib import Path
from urllib.parse import quote


DEFAULT_PASSWORD_FILE = Path("/app/data/secrets/runtime-db-password")


def load_or_create_password(path: Path) -> str:
    """Return the persisted runtime password, creating a URL-safe secret once."""
    if path.exists():
        password = path.read_text(encoding="utf-8").strip()
        if not password:
            raise RuntimeError(f"runtime database password file is empty: {path}")
        return password

    path.parent.mkdir(parents=True, exist_ok=True)
    password = secrets.token_urlsafe(48)
    try:
        with path.open("x", encoding="utf-8") as stream:
            stream.write(password + "\n")
    except FileExistsError:
        return load_or_create_password(path)
    try:
        path.chmod(0o600)
    except OSError:
        pass
    return password


def runtime_database_url(
    *,
    user: str,
    password: str,
    host: str,
    port: int,
    database: str,
) -> str:
    return (
        f"postgresql://{quote(user, safe='')}:{quote(password, safe='')}@"
        f"{host}:{port}/{quote(database, safe='')}"
    )


def provision_runtime_login(
    owner_url: str,
    *,
    password_file: Path,
    runtime_user: str,
) -> None:
    if not owner_url:
        raise RuntimeError("DATABASE_URL owner connection is required for provisioning")
    if runtime_user == "contract_agent_runtime":
        raise RuntimeError("runtime login and permission role must be different roles")

    import psycopg
    from psycopg import sql

    password = load_or_create_password(password_file)
    identifier = sql.Identifier(runtime_user)
    with psycopg.connect(owner_url, autocommit=True) as connection:
        with connection.cursor() as cursor:
            cursor.execute("SELECT current_user")
            owner_user = str(cursor.fetchone()[0])
            if owner_user == runtime_user:
                raise RuntimeError("migration owner and runtime database login must differ")
            cursor.execute(
                "SELECT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = %s)",
                (runtime_user,),
            )
            if not bool(cursor.fetchone()[0]):
                cursor.execute(sql.SQL("CREATE ROLE {}").format(identifier))
            cursor.execute(
                sql.SQL(
                    "ALTER ROLE {} WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE "
                    "NOINHERIT NOREPLICATION NOBYPASSRLS PASSWORD {}"
                ).format(identifier, sql.Literal(password))
            )
            cursor.execute(
                sql.SQL("GRANT contract_agent_runtime TO {}").format(identifier)
            )


def _connection_settings(password_file: Path) -> dict[str, object]:
    return {
        "user": os.getenv("POSTGRES_RUNTIME_USER", "contract_agent_app"),
        "password": load_or_create_password(password_file),
        "host": os.getenv("POSTGRES_HOST", "postgres"),
        "port": int(os.getenv("POSTGRES_PORT", "5432")),
        "database": os.getenv("POSTGRES_DB", "contract_agent"),
    }


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--password-file",
        type=Path,
        default=Path(os.getenv("POSTGRES_RUNTIME_PASSWORD_FILE", DEFAULT_PASSWORD_FILE)),
    )
    subparsers = parser.add_subparsers(dest="action", required=True)
    subparsers.add_parser("provision")
    execute = subparsers.add_parser("exec")
    execute.add_argument("command", nargs=argparse.REMAINDER)
    return parser


def main() -> None:
    args = _parser().parse_args()
    if args.action == "provision":
        provision_runtime_login(
            os.getenv("DATABASE_URL", ""),
            password_file=args.password_file,
            runtime_user=os.getenv("POSTGRES_RUNTIME_USER", "contract_agent_app"),
        )
        return

    if not args.command:
        raise SystemExit("exec requires a command")
    environment = os.environ.copy()
    environment["DATABASE_URL"] = runtime_database_url(
        **_connection_settings(args.password_file)
    )
    os.execvpe(args.command[0], args.command, environment)


if __name__ == "__main__":
    main()
