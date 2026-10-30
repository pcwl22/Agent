from pathlib import Path
import re

from packaging.version import Version
import yaml


ROOT = Path(__file__).resolve().parents[1]


def test_runtime_base_images_are_pinned_by_digest():
    backend = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    frontend = (ROOT / "frontend" / "Dockerfile").read_text(encoding="utf-8")
    compose = yaml.safe_load((ROOT / "docker-compose.yml").read_text(encoding="utf-8"))

    assert backend.splitlines()[0].startswith("FROM python@sha256:")
    assert "FROM node@sha256:" in frontend
    assert "FROM nginx@sha256:" in frontend
    assert compose["services"]["postgres"]["image"].startswith("postgres@sha256:")


def test_dependabot_covers_runtime_package_ecosystems():
    config = yaml.safe_load(
        (ROOT / ".github" / "dependabot.yml").read_text(encoding="utf-8")
    )
    ecosystems = {(item["package-ecosystem"], item["directory"]) for item in config["updates"]}

    assert ("pip", "/") in ecosystems
    assert ("npm", "/frontend") in ecosystems
    assert ("docker", "/") in ecosystems
    assert ("docker", "/frontend") in ecosystems


def test_ci_actions_are_pinned_and_supply_chain_gate_emits_sbom():
    workflows = "\n".join(
        path.read_text(encoding="utf-8")
        for path in (ROOT / ".github" / "workflows").glob("*.yml")
    )

    assert "uses: actions/checkout@v" not in workflows
    assert "uses: actions/setup-python@v" not in workflows
    assert "uses: actions/setup-node@v" not in workflows
    assert "python scripts/audit_dependencies.py --output-dir artifacts" in workflows
    assert "npm audit --audit-level=high" in workflows
    assert "python-sbom.cdx.json" in (ROOT / "scripts/audit_dependencies.py").read_text(encoding="utf-8")
    assert "frontend-sbom.cdx.json" in workflows


def test_restore_drill_requires_valid_sha256_and_schema_metadata():
    restore = (ROOT / "scripts" / "restore_postgres_drill.ps1").read_text(encoding="utf-8")

    assert "if (-not (Test-Path -LiteralPath $expectedMetadata))" in restore
    assert "Backup SHA256 metadata is required" in restore
    assert "^[a-fA-F0-9]{64}$" in restore
    assert "Backup schema revision metadata is invalid" in restore
    assert "$restoredSchemaRevision" in restore
    assert "$restoredSchemaRevision -ne $expectedSchemaRevision" in restore
    assert "Restored schema revision does not match backup metadata" in restore


def test_runtime_lock_uses_patched_pillow_and_excludes_load_test_stack():
    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    runtime_lock = (ROOT / "requirements.lock.txt").read_text(encoding="utf-8")
    performance = (ROOT / "requirements-performance.txt").read_text(encoding="utf-8")
    dev_lock = (ROOT / "requirements-dev.lock.txt").read_text(encoding="utf-8")
    performance_lock = (ROOT / "requirements-performance.lock.txt").read_text(encoding="utf-8")
    match = re.search(r"^pillow==([^\s\\]+)", runtime_lock, re.MULTILINE)

    assert match is not None
    assert Version(match.group(1)) >= Version("12.3.0")
    assert not re.search(r"^locust==", runtime_lock, re.MULTILINE)
    assert re.search(r"^locust==[^\s]+$", performance, re.MULTILINE)
    assert "ARG PIP_VERSION=25.1" in dockerfile
    assert "pip==$PIP_VERSION" in dockerfile
    assert "--require-hashes -r requirements.lock.txt" in dockerfile
    for lock in (runtime_lock, dev_lock, performance_lock):
        assert "--hash=sha256:" in lock


def test_ci_installs_the_hashed_development_lock():
    workflows = "\n".join(
        path.read_text(encoding="utf-8")
        for path in (ROOT / ".github" / "workflows").glob("*.yml")
    )

    assert "python -m pip install --upgrade pip" not in workflows
    assert "python -m pip install --require-hashes -r requirements-dev.lock.txt" in workflows
