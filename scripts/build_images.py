"""Build/load real images with optional local BuildKit cache and an identity receipt.

No registry push, credentials, deployment URL, or global cache pruning is used.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import subprocess
import time
import uuid

from scripts.verify_delivery import REPOSITORY, require, source_identity


def dependency_fingerprint(root: Path, component: str, platform: str) -> str:
    if component == "backend":
        names = [
            "Dockerfile",
            ".dockerignore",
            "requirements.txt",
            "requirements.lock.txt",
            "scripts/apply_nltk_patch.py",
        ]
        names += [
            p.relative_to(root).as_posix()
            for p in (root / "security").rglob("*")
            if p.is_file() and "__pycache__" not in p.parts and p.suffix != ".pyc"
        ]
    else:
        names = [
            "frontend/" + p
            for p in (
                "Dockerfile",
                ".dockerignore",
                "package.json",
                "package-lock.json",
            )
        ]
    files = {
        name: hashlib.sha256((root / name).read_bytes()).hexdigest()
        for name in sorted(names)
    }
    return hashlib.sha256(
        json.dumps({"platform": platform, "files": files}, sort_keys=True).encode()
    ).hexdigest()


def parse_vertices(log: str) -> list[dict]:
    vertices = {}
    for line in log.splitlines():
        match = re.match(
            r"^#(\d+) (?:\[[^]]+\] )?((?:RUN|COPY|FROM) .+|load metadata .+|load build context|exporting cache .+|importing cache manifest .+)$",
            line,
        )
        if match:
            vertices.setdefault(
                match[1], {"instruction": match[2], "cached": False, "seconds": None}
            )
        match = re.match(r"^#(\d+) (CACHED|DONE(?: ([0-9.]+)s)?)$", line)
        if match and match[1] in vertices:
            vertices[match[1]].update(
                cached=match[2] == "CACHED", seconds=float(match[3] or 0)
            )
    return list(vertices.values())


def dependency_vertices(vertices: list[dict]) -> list[dict]:
    return [
        v
        for v in vertices
        if v["instruction"].startswith("RUN ")
        and ("pip install" in v["instruction"] or "npm ci" in v["instruction"])
    ]


def promote_caches(root: Path) -> list[dict]:
    """Publish at the restore path, keeping the previous input as a backup."""
    root = root.resolve()
    moves = []
    for component in ("backend", "frontend"):
        incoming = root / component / "input"
        outgoing = root / component / "output"
        backup = root / component / ("previous-" + uuid.uuid4().hex[:12])
        require(
            all(p.resolve().is_relative_to(root) for p in (incoming, outgoing, backup)),
            "Cache promotion path escapes the selected cache root",
        )
        require(
            (outgoing / "index.json").is_file() and not backup.exists(),
            "Missing new cache output",
        )
        moves.append((component, incoming, outgoing, backup))
    results = []
    for component, incoming, outgoing, backup in moves:
        if incoming.exists():
            incoming.rename(backup)
        try:
            outgoing.rename(incoming)
        except Exception:
            if backup.exists():
                backup.rename(incoming)
            raise
        results.append(
            {
                "component": component,
                "published": str(incoming),
                "previous": str(backup) if backup.exists() else None,
            }
        )
    return results


def validate_receipt(path: Path, source: dict, images: dict[str, str]) -> dict:
    receipt = json.loads(path.read_text(encoding="utf-8"))
    require(
        receipt.get("schema") == "contract-agent-build/v1"
        and receipt.get("status") == "passed",
        "Build receipt is not a successful build",
    )
    require(receipt.get("source_unchanged") is True, "Build source was not stable")
    require(
        receipt["source"]["head"] == source["head"]
        and receipt["source"]["manifest_sha256"] == source["manifest_sha256"],
        "Build receipt source differs",
    )
    require(receipt.get("images") == images, "Build receipt image IDs differ")
    builds = receipt.get("builds", [])
    require(
        len(builds) == 2 and {b["image"] for b in builds} == set(images),
        "Incomplete image build receipt",
    )
    require(
        len(images) == 2
        and {b.get("component") for b in builds} == {"backend", "frontend"},
        "Build receipt must contain both components",
    )
    require(
        all(
            b.get("exit_code") == 0 and b.get("runtime_validated") is True
            for b in builds
        ),
        "Unvalidated image in build receipt",
    )
    return {
        "schema": receipt["schema"],
        "source": receipt["source"],
        "images": receipt["images"],
        "builds": builds,
        "source_unchanged": True,
        "status": "passed",
    }


class ImageBuild:
    def __init__(self, args):
        self.args = args
        self.output = args.output_dir.resolve() / (
            "image-build-" + uuid.uuid4().hex[:16]
        )
        self.output.mkdir(parents=True, exist_ok=False)
        self.receipt = (
            args.receipt.resolve() if args.receipt else self.output / "result.json"
        )
        self.result = {
            "schema": "contract-agent-build/v1",
            "status": "running",
            "builds": [],
            "images": {},
            "started_at": datetime.now(timezone.utc).isoformat(),
            "platform": args.platform,
            "builder": args.builder,
            "cold": args.cold,
            "cache_read_only": args.cache_read_only,
        }

    def command(self, args, label, timeout=1800):
        result = subprocess.run(
            args, cwd=REPOSITORY, capture_output=True, timeout=timeout
        )
        log = (result.stdout + result.stderr).decode(errors="replace")
        (self.output / (label + ".log")).write_text(log, encoding="utf-8")
        require(
            result.returncode == 0,
            f"Build command failed; see {self.output / (label + '.log')}",
        )
        return log

    def image_id(self, image, component):
        return self.command(
            ["docker", "image", "inspect", image, "--format", "{{.Id}}"],
            component + "-id",
        ).strip()

    def runtime_validation(self, image, component):
        if component == "backend":
            code = """
import os, pathlib, subprocess, sys
assert os.geteuid() != 0
assert all(not pathlib.Path('/app', p).exists() for p in ('tests','verification','artifacts','.env','data/secrets'))
assert {p.name for p in pathlib.Path('/app/scripts').glob('*.py')} == {
    'apply_nltk_patch.py','runtime_database.py','provision_tenant.py','repair_production_rule_baseline.py','ingest_knowledge.py'}
subprocess.run([sys.executable,'-m','pip','check'],check=True)
subprocess.run([sys.executable,'scripts/apply_nltk_patch.py','--check'],check=True)
subprocess.run([sys.executable,'-m','unittest','security.nltk_backport.regression','-q'],check=True)
import app.api, app.worker
from app.version import current_version
assert current_version() == pathlib.Path('/app/VERSION').read_text().strip()
print('Runtime identity, backport, dependencies and packaging verified')
"""
            args = [
                "docker",
                "run",
                "--rm",
                "--network",
                "none",
                "-e",
                "APP_ENVIRONMENT=development",
                "-e",
                "JOB_RUN_INLINE=false",
                "--entrypoint",
                "python",
                image,
                "-c",
                code,
            ]
        else:
            args = [
                "docker",
                "run",
                "--rm",
                "--network",
                "none",
                "--entrypoint",
                "sh",
                image,
                "-c",
                'test "$(id -u)" != 0 && test -s /usr/share/nginx/html/index.html && test -f /etc/nginx/templates/default.conf.template',
            ]
        self.command(args, component + "-validation", timeout=120)

    def build(self, component, image, context):
        command = [
            "docker",
            "buildx",
            "build",
            "--progress=plain",
            "--load",
            "--platform",
            self.args.platform,
            "--metadata-file",
            str(self.output / (component + "-metadata.json")),
            "-t",
            image,
        ]
        if self.args.builder:
            command += ["--builder", self.args.builder]
        if self.args.cold:
            command.append("--no-cache")
        imported = False
        if self.args.cache_root:
            cache = self.args.cache_root.resolve() / component
            require("," not in str(cache), "Cache path cannot contain a comma")
            incoming, outgoing = cache / "input", cache / "output"
            if not self.args.cache_read_only:
                require(
                    not outgoing.exists(),
                    "Cache export directory must be new; keep input and output separate",
                )
            if not self.args.cold and (incoming / "index.json").is_file():
                imported = True
                command += ["--cache-from", "type=local,src=" + str(incoming)]
            if not self.args.cache_read_only:
                command += [
                    "--cache-to",
                    "type=local,dest=" + str(outgoing) + ",mode=max",
                ]
        command.append(context)
        print(
            "Building " + component + (" (no layer cache)" if self.args.cold else ""),
            flush=True,
        )
        began = time.perf_counter()
        log = self.command(command, component + "-build")
        build_seconds = time.perf_counter() - began
        vertices = parse_vertices(log)
        dependencies = dependency_vertices(vertices)
        require(dependencies, "Build dependency step was not observed")
        if self.args.require_dependency_cache:
            require(
                all(v["cached"] for v in dependencies),
                "Expected dependency cache was not reused",
            )
        began = time.perf_counter()
        self.runtime_validation(image, component)
        row = {
            "component": component,
            "image": image,
            "exit_code": 0,
            "build_seconds": build_seconds,
            "validation_seconds": time.perf_counter() - began,
            "runtime_validated": True,
            "cache_import_attempted": imported,
            "cache_exported": self.args.cache_root is not None
            and not self.args.cache_read_only,
            "dependency_fingerprint": dependency_fingerprint(
                REPOSITORY, component, self.args.platform
            ),
            "dependency_steps_cached": all(v["cached"] for v in dependencies),
            "vertices": vertices,
        }
        self.result["builds"].append(row)
        self.result["images"][image] = self.image_id(image, component)

    def run(self):
        try:
            self.result["source"] = source_identity(REPOSITORY)
            self.result["buildx_version"] = self.command(
                ["docker", "buildx", "version"], "buildx-version"
            ).strip()
            self.build("backend", self.args.backend_image, ".")
            self.build("frontend", self.args.frontend_image, "frontend")
            after = source_identity(REPOSITORY)
            self.result["source_unchanged"] = after == self.result["source"]
            require(
                self.result["source_unchanged"], "Source changed during image build"
            )
            self.result["status"] = "passed"
        except Exception as exc:
            self.result.update(status="failed", error=str(exc))
        finally:
            self.result["finished_at"] = datetime.now(timezone.utc).isoformat()
            self.receipt.parent.mkdir(parents=True, exist_ok=True)
            serialized = json.dumps(self.result, indent=2)
            self.receipt.write_text(serialized, encoding="utf-8")
            (self.output / "result.json").write_text(serialized, encoding="utf-8")
        print(f"{self.result['status']}: {self.receipt}", flush=True)
        return 0 if self.result["status"] == "passed" else 1


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--output-dir", type=Path, default=REPOSITORY / "artifacts/build")
    cli.add_argument("--receipt", type=Path)
    cli.add_argument("--backend-image", default="contract-agent-backend:build-ci")
    cli.add_argument("--frontend-image", default="contract-agent-frontend:build-ci")
    cli.add_argument("--builder")
    cli.add_argument(
        "--platform", choices=("linux/amd64", "linux/arm64"), default="linux/amd64"
    )
    cli.add_argument("--cache-root", type=Path)
    cli.add_argument("--cache-read-only", action="store_true")
    cli.add_argument(
        "--promote-cache",
        action="store_true",
        help="Promote validated exports to the stable restore path",
    )
    cli.add_argument("--cold", action="store_true")
    cli.add_argument("--require-dependency-cache", action="store_true")
    cli.add_argument(
        "--cache-keys",
        action="store_true",
        help="Print dependency keys without running Docker",
    )
    args = cli.parse_args()
    if args.promote_cache:
        if args.cache_root is None or args.cache_read_only:
            cli.error("cache promotion requires a writable --cache-root")
        print(json.dumps(promote_caches(args.cache_root)))
        return 0
    if args.cache_read_only and args.cache_root is None:
        cli.error("--cache-read-only requires --cache-root")
    if args.cache_keys:
        for component in ("backend", "frontend"):
            print(
                f"{component}={dependency_fingerprint(REPOSITORY, component, args.platform)}"
            )
        return 0
    if args.cold and args.require_dependency_cache:
        cli.error("--cold cannot require a cache hit")
    if args.backend_image == args.frontend_image:
        cli.error("backend and frontend must use distinct image tags")
    return ImageBuild(args).run()


if __name__ == "__main__":
    raise SystemExit(main())
