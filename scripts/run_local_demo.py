"""Run a rule-only localhost demo without changing deployment configuration."""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from collections.abc import Mapping
from pathlib import Path

from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[1]


def demo_environment(
    base: Mapping[str, str], report_dir: Path, frontend_port: int = 5173
) -> dict[str, str]:
    """Retain identities/secrets, isolate storage and use no external services."""
    return {
        **base,
        "APP_ENVIRONMENT": "development",
        "DATABASE_URL": "",
        "JOB_RUN_INLINE": "true",
        "REPORT_STORE_DIR": str(report_dir.resolve()),
        "CONTRACT_STORE_DIR": str((report_dir.parent / "contracts").resolve()),
        "REDIS_URL": "",
        "RAG_ENABLED": "false",
        "RAG_LLM_ENABLED": "false",
        "OCR_ENABLED": "false",
        "LLM_API_KEY": "",
        "DEEPSEEK_API_KEY": "",
        "EMBEDDING_API_KEY": "",
        "CORS_ALLOW_ORIGINS": f"http://localhost:{frontend_port},http://127.0.0.1:{frontend_port}",
        "TRUSTED_HOSTS": "localhost,127.0.0.1",
        "PYTHONUTF8": "1",
        "PYTHONIOENCODING": "utf-8",
    }


def port_number(value: str) -> int:
    port = int(value)
    if not 1 <= port <= 65535:
        raise argparse.ArgumentTypeError("port must be between 1 and 65535")
    return port


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=port_number, default=18081)
    parser.add_argument("--frontend-port", type=port_number, default=5173)
    parser.add_argument(
        "--report-dir", type=Path, default=ROOT / "data/outputs/local-demo/reports"
    )
    args = parser.parse_args()
    # Pass empty overrides explicitly to the child, so its .env cannot restore
    # DATABASE_URL or API keys from the deployment configuration.
    base = {key: value for key, value in dotenv_values(ROOT / ".env").items() if value is not None}
    base.update(os.environ)
    environment = demo_environment(base, args.report_dir, args.frontend_port)
    print(
        f"Local demo: http://127.0.0.1:{args.port}; rule-only, single-tenant JSON storage.\n"
        f"Reports: {environment['REPORT_STORE_DIR']}\n"
        "Existing authentication retained; .env is unchanged. Not a production deployment.",
        flush=True,
    )
    try:
        return subprocess.call(
            [sys.executable, "-m", "uvicorn", "app.api:app", "--host", "127.0.0.1", "--port", str(args.port)],
            cwd=ROOT,
            env=environment,
        )
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
