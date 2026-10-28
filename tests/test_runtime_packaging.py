"""Exercise the Python layout copied by the production Dockerfile."""

import ast
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[1]


def test_packaged_runtime_entrypoints_import_without_checkout_or_experiments(tmp_path):
    # Materialize local COPY inputs, not the build environment or application data.
    for line in (ROOT / "Dockerfile").read_text(encoding="utf-8").splitlines():
        if not line.startswith("COPY "):
            continue
        *sources, destination = shlex.split(line)[1:]
        target = tmp_path / destination
        for source in sources:
            origin = ROOT / source
            if origin.is_dir():
                shutil.copytree(
                    origin,
                    target,
                    dirs_exist_ok=True,
                    ignore=shutil.ignore_patterns("__pycache__"),
                )
            else:
                if destination.endswith("/") or len(sources) > 1:
                    target.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(origin, target / origin.name)
                else:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(origin, target)

    assert not (tmp_path / "verification").exists()
    for script in (tmp_path / "scripts").glob("*.py"):
        for node in ast.walk(ast.parse(script.read_text(encoding="utf-8"))):
            modules = (
                [alias.name for alias in node.names]
                if isinstance(node, ast.Import)
                else ([node.module or ""] if isinstance(node, ast.ImportFrom) else [])
            )
            assert not any(
                name == "verification" or name.startswith("verification.")
                for name in modules
            )

    environment = {
        **os.environ,
        "PYTHONPATH": str(tmp_path),
        "APP_ENVIRONMENT": "development",
    }
    commands = [
        [
            "-c",
            "import app.api, app.worker; from app.storage import JsonReportStore, InMemoryStore",
        ],
        ["-m", "alembic", "heads"],
        *[
            ["-m", module, "--help"]
            for module in (
                "scripts.runtime_database",
                "scripts.provision_tenant",
                "scripts.repair_production_rule_baseline",
                "scripts.ingest_knowledge",
            )
        ],
    ]
    for command in commands:
        result = subprocess.run(
            [sys.executable, *command],
            cwd=tmp_path,
            env=environment,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
        )
        assert result.returncode == 0, f"{command}: {result.stderr}"
