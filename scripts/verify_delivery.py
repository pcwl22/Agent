"""Build and verify an isolated API/worker stack, exports and paired recovery.

Run: python -m scripts.verify_delivery
Evidence is retained under artifacts/delivery/<random run>; Docker resources are
removed on success and failure. This command never accepts a deployment URL.
"""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import hashlib
import io
import ipaddress
import json
import os
from pathlib import Path
import secrets
import statistics
import subprocess
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
import uuid
import zipfile

import yaml


REPOSITORY = Path(__file__).resolve().parents[1]
TEMPLATE = REPOSITORY / "deploy/compose.verify.yml"
SYNTHETIC_CONTRACT = (
    "第一条 付款。甲方应在验收后十日内付款。第二条 变更。甲方可以单方变更合同。"
)


def require(condition: object, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def source_identity(root: Path) -> dict:
    paths = subprocess.run(
        [
            "git",
            "ls-files",
            "--cached",
            "--others",
            "--exclude-standard",
            "--",
            "app",
            "tests",
            "scripts",
            "deploy",
            "migrations",
            "rules",
            "knowledge",
            "frontend/src",
            "frontend/e2e",
            "frontend/package.json",
            "frontend/package-lock.json",
            "Dockerfile",
            "frontend/Dockerfile",
            "frontend/nginx.conf",
            "requirements*.txt",
            "mypy.ini",
            "VERSION",
            "alembic.ini",
            ".dockerignore",
            "security",
            "frontend/.dockerignore",
            "frontend/index.html",
            "frontend/vite.config.ts",
            "frontend/tsconfig*.json",
            "frontend/public",
        ],
        cwd=root,
        capture_output=True,
        check=True,
        text=True,
    ).stdout.splitlines()
    files = {
        name: hashlib.sha256((root / name).read_bytes()).hexdigest()
        for name in sorted(set(paths))
        if (root / name).is_file()
    }
    head = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=root,
        capture_output=True,
        check=True,
        text=True,
    ).stdout.strip()
    return {
        "head": head,
        "files": files,
        "manifest_sha256": hashlib.sha256(
            json.dumps(files, sort_keys=True).encode()
        ).hexdigest(),
    }


class DeliveryVerification:
    def __init__(self, args: argparse.Namespace) -> None:
        self.args = args
        self.project = "agent-verify-" + uuid.uuid4().hex[:16]
        self.output = args.output_dir.resolve() / self.project
        self.output.mkdir(parents=True, exist_ok=False)
        self.compose_file = self.output / "compose.yml"
        self.compose_file.write_bytes(TEMPLATE.read_bytes())
        # Explicit empty env file prevents loading a developer's deployment .env.
        self.env_file = self.output / "empty.env"
        self.env_file.touch()
        self.backend_image = (
            args.backend_image or f"contract-agent-backend:{self.project}"
        )
        self.frontend_image = (
            args.frontend_image or f"contract-agent-frontend:{self.project}"
        )
        self.password = secrets.token_urlsafe(24)
        self.environment = {
            **os.environ,
            "VERIFY_BACKEND_IMAGE": self.backend_image,
            "VERIFY_FRONTEND_IMAGE": self.frontend_image,
            "VERIFY_DB_PASSWORD": self.password,
        }
        self.restore_volume = self.project + "_restoredata"
        self.address_guard = self.project + "-address-guard"
        self.subnet_probe = self.project + "-subnet-probe"
        self.subnet_probe_created = False
        self.copy_container = self.project + "-copy"
        self.started = False
        self.restore_volume_created = False
        self.base_url = ""
        self.sequence = 0
        self.result: dict = {
            "schema": "contract-agent-delivery/v1",
            "project": self.project,
            "started_at": datetime.now(timezone.utc).isoformat(),
            "status": "running",
            "external_llm": False,
            "rag": False,
            "build_skipped": args.skip_build,
        }

    def command(
        self,
        *arguments: str,
        data: bytes | None = None,
        timeout: int = 120,
        binary: bool = False,
    ) -> bytes:
        self.sequence += 1
        log = self.output / f"command-{self.sequence:03d}.log"
        try:
            completed = subprocess.run(
                arguments,
                cwd=REPOSITORY,
                env=self.environment,
                input=data,
                capture_output=True,
                timeout=timeout,
            )
        except subprocess.TimeoutExpired as exc:
            log.write_text(
                (exc.stderr or b"")
                .decode(errors="replace")
                .replace(self.password, "<redacted>"),
                encoding="utf-8",
            )
            raise RuntimeError(f"Command timed out; see {log.name}") from exc
        stdout = (
            f"<{len(completed.stdout)} binary bytes>"
            if binary
            else completed.stdout.decode(errors="replace")
        )
        log.write_text(
            (stdout + "\n" + completed.stderr.decode(errors="replace")).replace(
                self.password, "<redacted>"
            ),
            encoding="utf-8",
        )
        if completed.returncode:
            raise RuntimeError(f"Command exited {completed.returncode}; see {log.name}")
        return completed.stdout

    def compose(
        self, *arguments: str, timeout: int = 120, config: Path | None = None
    ) -> bytes:
        return self.command(
            "docker",
            "compose",
            "--env-file",
            str(self.env_file),
            "-p",
            self.project,
            "-f",
            str(config or self.compose_file),
            *arguments,
            timeout=timeout,
        )

    def request(
        self, path: str, data: bytes | None = None, content_type: str | None = None
    ) -> bytes:
        headers = {"Content-Type": content_type} if content_type else {}
        with urlopen(
            Request(self.base_url + path, data=data, headers=headers), timeout=30
        ) as response:
            return response.read()

    def json(
        self, path: str, data: bytes | None = None, content_type: str | None = None
    ):
        return json.loads(self.request(path, data, content_type))

    def wait_live(self) -> None:
        deadline = time.monotonic() + self.args.startup_timeout
        while time.monotonic() < deadline:
            try:
                if self.json("/api/health/live")["status"] == "ok":
                    return
            except (URLError, HTTPError, OSError):
                pass
            time.sleep(0.5)
        raise RuntimeError("API liveness deadline exceeded")

    def wait_job(self, task_id: str) -> dict:
        deadline = time.monotonic() + self.args.review_timeout
        while time.monotonic() < deadline:
            task = self.json("/api/tasks/" + task_id)
            if task["status"] == "succeeded":
                return task
            require(
                task["status"] not in {"failed", "dead_letter"},
                "Review failed: " + task_id,
            )
            time.sleep(0.25)
        raise RuntimeError("Review deadline exceeded: " + task_id)

    def job_timing(self, task_id: str) -> dict:
        job = self.json("/api/review-jobs/" + task_id)
        timing = {key: job[key] for key in (
            "enqueued_at", "first_started_at", "completed_at", "cycle_attempts",
        )}
        require(job["status"] == "succeeded", "Timing check requires a completed task")
        stamps = [datetime.fromisoformat(timing[key]) for key in ("enqueued_at", "first_started_at", "completed_at")]
        require(stamps[0] <= stamps[1] <= stamps[2], "Invalid persisted job timeline")
        require(1 <= timing["cycle_attempts"] <= job["attempts"], "Invalid timing cycle attempts")
        return timing

    def worker_metrics(self, timing: dict) -> dict:
        # Scrape the real worker over the private network, not a new process's registry.
        code = """
import json, time
from urllib.request import urlopen
from prometheus_client.parser import text_string_to_metric_families
wanted = {'job_first_queue_duration_seconds_count', 'job_cycle_duration_seconds_count',
          'job_first_queue_duration_seconds_sum', 'job_cycle_duration_seconds_sum',
          'job_queue_snapshot_timestamp_seconds', 'worker_last_poll_timestamp_seconds',
          'worker_inflight_jobs', 'worker_lease_heartbeat_timestamp_seconds'}
for _ in range(50):
    body = urlopen('http://worker:9101/metrics', timeout=5).read().decode()
    values = {s.name: s.value for f in text_string_to_metric_families(body) for s in f.samples
              if s.name in wanted and s.labels.get('tenant_id') == 'default'
              and s.labels.get('status', 'succeeded') == 'succeeded'}
    if (wanted <= values.keys() and values['worker_inflight_jobs'] == 0
            and all(values[k] > 0 for k in wanted - {'worker_inflight_jobs',
                'job_first_queue_duration_seconds_sum', 'job_cycle_duration_seconds_sum'})):
        print(json.dumps(values)); break
    time.sleep(0.2)
else:
    raise RuntimeError('Worker timing or health metrics did not become ready')
"""
        values = json.loads(self.compose("exec", "-T", "backend", "python", "-c", code, timeout=30))
        enqueued = datetime.fromisoformat(timing["enqueued_at"])
        for prefix, end_key in (
            ("job_first_queue_duration_seconds", "first_started_at"),
            ("job_cycle_duration_seconds", "completed_at"),
        ):
            expected = (datetime.fromisoformat(timing[end_key]) - enqueued).total_seconds()
            require(values[prefix + "_count"] == 1, "Timing sample count differs from isolated job count")
            require(abs(values[prefix + "_sum"] - expected) < 0.000001, "Worker timing metric differs from database timeline")
        return values

    def exports(self, contract_id: str) -> None:
        for format in ("markdown", "pdf", "docx"):
            body = self.request(f"/api/contracts/{contract_id}/report?format={format}")
            require(body, "Empty " + format + " export")
            if format == "pdf":
                require(body.startswith(b"%PDF"), "Invalid PDF export")
            if format == "docx":
                with zipfile.ZipFile(io.BytesIO(body)) as document:
                    require(
                        "word/document.xml" in document.namelist(),
                        "Invalid DOCX export",
                    )

    def proxy_boundaries(self) -> None:
        payload = json.dumps(
            {"username": "delivery-check", "password": "invalid-test-password"}
        ).encode()
        try:
            self.request("/api/auth/login", payload, "application/json")
        except HTTPError as exc:
            require(
                exc.code == 401 and "detail" in json.loads(exc.read()),
                "Login URI no longer reaches authentication",
            )
        else:
            raise RuntimeError("Invalid login unexpectedly succeeded")
        try:
            self.request("/api/metrics")
        except HTTPError as exc:
            require(exc.code == 404, "Frontend exposed the metrics endpoint")
        else:
            raise RuntimeError("Frontend exposed the metrics endpoint")

    def address(self, container: str) -> str:
        networks = json.loads(
            self.command(
                "docker",
                "inspect",
                container,
                "--format",
                "{{json .NetworkSettings.Networks}}",
            )
        )
        require(len(networks) == 1, "Expected a single backend network")
        return next(iter(networks.values()))["IPAddress"]

    def nginx_workers(self, container: str) -> list[str]:
        processes = self.command(
            "docker", "exec", container, "ps", "-o", "pid,args"
        ).decode()
        workers = sorted(
            line.split()[0]
            for line in processes.splitlines()
            if "nginx: worker process" in line
        )
        require(workers, "Could not identify Nginx workers")
        return workers

    def configure_network(self) -> None:
        # Let Docker select a free pool, then explicitly declare that subnet.
        # Older engines require user-configured IPAM for the address guard.
        self.command("docker", "network", "create", self.subnet_probe)
        self.subnet_probe_created = True
        pools = json.loads(
            self.command(
                "docker",
                "network",
                "inspect",
                self.subnet_probe,
                "--format",
                "{{json .IPAM.Config}}",
            )
        )
        subnet = next(
            item["Subnet"]
            for item in pools
            if ipaddress.ip_network(item["Subnet"]).version == 4
        )
        self.command("docker", "network", "rm", self.subnet_probe)
        self.subnet_probe_created = False
        config = yaml.safe_load(self.compose_file.read_text(encoding="utf-8"))
        config["networks"] = {"default": {"ipam": {"config": [{"subnet": subnet}]}}}
        self.compose_file.write_text(
            yaml.safe_dump(config, sort_keys=False), encoding="utf-8"
        )
        self.result["network_subnet"] = subnet

    def query_baseline(self) -> list[dict]:
        measurements = []
        for concurrency in (1, 4):

            def query(_: int) -> float:
                started = time.perf_counter()
                require("items" in self.json("/api/reports"), "Invalid report list")
                return (time.perf_counter() - started) * 1000

            started = time.perf_counter()
            with ThreadPoolExecutor(max_workers=concurrency) as pool:
                samples = list(pool.map(query, range(self.args.query_count)))
            measurements.append(
                {
                    "concurrency": concurrency,
                    "requests": len(samples),
                    "p50_ms": statistics.median(samples),
                    "p95_ms": sorted(samples)[
                        max(0, (len(samples) * 95 + 99) // 100 - 1)
                    ],
                    "rps": len(samples) / (time.perf_counter() - started),
                    "errors": 0,
                }
            )
        return measurements

    def recover(self, contract_id: str, first_task: str, report: dict) -> None:
        first_timing = self.job_timing(first_task)
        frontend = self.compose("ps", "-q", "frontend").decode().strip()
        workers_before = self.nginx_workers(frontend)
        backend = self.compose("ps", "-q", "backend").decode().strip()
        old_address = self.address(backend)
        self.compose("stop", "worker")
        queued = self.json(f"/api/contracts/{contract_id}/review", b"")
        require(
            self.json("/api/tasks/" + queued["task_id"])["status"] == "queued",
            "Expected queued task",
        )
        self.compose("stop", "backend")
        postgres = self.compose("ps", "-a", "-q", "postgres").decode().strip()
        dump = self.command(
            "docker",
            "exec",
            postgres,
            "pg_dump",
            "-U",
            "contract_agent",
            "-Fc",
            "contract_agent_test",
            binary=True,
        )
        (self.output / "isolated-backup.dump").write_bytes(dump)
        self.command(
            "docker",
            "exec",
            postgres,
            "createdb",
            "-U",
            "contract_agent",
            "contract_agent_restore_verify",
        )
        self.command(
            "docker",
            "exec",
            "-i",
            postgres,
            "pg_restore",
            "-U",
            "contract_agent",
            "-d",
            "contract_agent_restore_verify",
            data=dump,
        )
        existing = self.command(
            "docker",
            "volume",
            "ls",
            "-q",
            "--filter",
            "name=^" + self.restore_volume + "$",
        )
        require(not existing.strip(), "Generated restore volume already exists")
        self.command("docker", "volume", "create", self.restore_volume)
        self.restore_volume_created = True
        copy_code = (
            "import os,shutil; shutil.copytree('/source','/target',dirs_exist_ok=True); "
            "[os.chown(os.path.join(r,n),10001,10001) for r,ds,fs in os.walk('/target') for n in ds+fs]; "
            "os.chown('/target',10001,10001)"
        )
        self.command(
            "docker",
            "run",
            "--rm",
            "--name",
            self.copy_container,
            "--user",
            "0:0",
            "-v",
            self.project + "_data:/source:ro",
            "-v",
            self.restore_volume + ":/target",
            self.backend_image,
            "python",
            "-c",
            copy_code,
        )
        config = yaml.safe_load(self.compose_file.read_text(encoding="utf-8"))
        # Reserve the released backend IP without changing the frontend's
        # network/default gateway or published host port.
        network = (
            self.command(
                "docker",
                "inspect",
                backend,
                "--format",
                "{{range $name, $value := .NetworkSettings.Networks}}{{$name}}{{end}}",
            )
            .decode()
            .strip()
        )
        self.compose("rm", "-f", "backend")
        self.command(
            "docker",
            "run",
            "-d",
            "--name",
            self.address_guard,
            "--network",
            network,
            "--ip",
            old_address,
            self.backend_image,
            "python",
            "-c",
            "import time; time.sleep(3600)",
        )
        config["volumes"]["restored"] = {"external": True, "name": self.restore_volume}
        for service in ("backend", "worker"):
            config["services"][service]["environment"]["POSTGRES_DB"] = (
                "contract_agent_restore_verify"
            )
            config["services"][service]["volumes"] = ["restored:/app/data"]
        restore_config = self.output / "restore-compose.yml"
        restore_config.write_text(
            yaml.safe_dump(config, sort_keys=False), encoding="utf-8"
        )
        recovery_started = time.monotonic()
        self.compose(
            "up",
            "-d",
            "--no-deps",
            "--force-recreate",
            "backend",
            "worker",
            config=restore_config,
        )
        new_backend = self.compose("ps", "-q", "backend").decode().strip()
        new_address = self.address(new_backend)
        require(new_address != old_address, "Backend IP did not change")
        require(
            self.compose("ps", "-q", "frontend").decode().strip() == frontend,
            "Frontend was recreated",
        )
        frontend_url = (
            "http://" + self.compose("port", "frontend", "8080").decode().strip()
        )
        require(frontend_url == self.base_url, "Frontend published port changed")
        self.result["backend_recovery"] = {
            "old_address": old_address,
            "new_address": new_address,
            "frontend_unchanged": True,
            "nginx_reload": False,
        }
        self.wait_live()
        workers_after = self.nginx_workers(frontend)
        require(
            workers_after == workers_before,
            "Nginx workers changed during backend recovery",
        )
        self.result["backend_recovery"]["nginx_workers_unchanged"] = True
        self.result["backend_recovery"]["seconds"] = time.monotonic() - recovery_started
        self.proxy_boundaries()
        self.wait_job(queued["task_id"])
        self.exports(contract_id)
        require(self.job_timing(first_task) == first_timing, "Completed timing changed after restore")
        self.result["restored_job_timing"] = self.job_timing(queued["task_id"])
        self.result["restored_worker_metrics"] = self.worker_metrics(self.result["restored_job_timing"])
        self.result["restored_job_metrics_match_database"] = True
        checkpoint_code = (
            "from app.agent import ContractReviewAgent; r=ContractReviewAgent().review_task("
            + repr(first_task)
            + ", '/missing-input.txt', 'smoke.txt'); assert r.report_id == "
            + repr(report["report_id"])
        )
        self.compose(
            "exec",
            "-T",
            "backend",
            "python",
            "-m",
            "scripts.runtime_database",
            "exec",
            "python",
            "-c",
            checkpoint_code,
        )
        restored = self.json(f"/api/contracts/{contract_id}/report")
        require(
            restored["source_sha256"] == report["source_sha256"],
            "Restored source fingerprint differs",
        )
        self.result.update(
            {
                "restore_passed": True,
                "restored_task": queued["task_id"],
                "backup_sha256": hashlib.sha256(dump).hexdigest(),
                "nginx_reload": False,
            }
        )

    def start_stack(self) -> None:
        require(getattr(self.args, "build_receipt", None) is None or self.args.skip_build,
                "--build-receipt requires --skip-build")
        print("Checking Docker and recording source identity", flush=True)
        self.command("docker", "version", "--format", "{{.Server.Version}}")
        self.result["source"] = source_identity(REPOSITORY)
        if not self.args.skip_build:
            for image, context in (
                (self.backend_image, "."),
                (self.frontend_image, "frontend"),
            ):
                print("Building " + image, flush=True)
                self.command(
                    "docker",
                    "build",
                    "-t",
                    image,
                    context,
                    timeout=self.args.build_timeout,
                )
        self.result["images"] = {
            image: self.command(
                "docker", "image", "inspect", image, "--format", "{{.Id}}"
            )
            .decode()
            .strip()
            for image in (self.backend_image, self.frontend_image)
        }
        self.result["build_verified"] = not self.args.skip_build
        if getattr(self.args, "build_receipt", None) is not None:
            from scripts.build_images import validate_receipt

            require(self.args.skip_build, "--build-receipt requires --skip-build")
            self.result["build_receipt"] = validate_receipt(
                self.args.build_receipt, self.result["source"], self.result["images"],
            )
            self.result["build_verified"] = True
        self.configure_network()
        self.compose("config", "--quiet")
        existing = self.command(
            "docker",
            "ps",
            "-a",
            "-q",
            "--filter",
            "label=com.docker.compose.project=" + self.project,
        )
        require(not existing.strip(), "Generated project already exists")
        volumes = self.command(
            "docker", "volume", "ls", "-q", "--filter", "name=^" + self.project + "_"
        )
        require(not volumes.strip(), "Generated project volumes already exist")
        print("Starting isolated project " + self.project, flush=True)
        self.started = True  # Includes cleanup after a partially failed up.
        self.compose("up", "-d", timeout=self.args.startup_timeout)
        self.base_url = (
            "http://" + self.compose("port", "frontend", "8080").decode().strip()
        )
        self.wait_live()

    def verify(self) -> None:
        self.start_stack()
        require(
            b'<div id="app"></div>' in self.request("/"),
            "Frontend did not serve the app",
        )
        boundary = "verify" + uuid.uuid4().hex
        upload = (
            f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="smoke.txt"\r\n'
            f"Content-Type: text/plain\r\n\r\n{SYNTHETIC_CONTRACT}\r\n--{boundary}--\r\n"
        ).encode()
        contract = self.json(
            "/api/contracts/upload", upload, "multipart/form-data; boundary=" + boundary
        )
        contract_id = contract["contract_id"]
        started = time.perf_counter()
        task = self.json(f"/api/contracts/{contract_id}/review", b"")
        completed = self.wait_job(task["task_id"])
        self.result["job_timing"] = self.job_timing(task["task_id"])
        self.result["review_seconds"] = time.perf_counter() - started
        require(
            len(completed["agents"]) == 4
            and all(a["status"] == "completed" for a in completed["agents"]),
            "Incomplete agents",
        )
        report = self.json(f"/api/contracts/{contract_id}/report")
        require(
            report["source_sha256"]
            == hashlib.sha256(SYNTHETIC_CONTRACT.encode()).hexdigest(),
            "Source fingerprint differs",
        )
        self.exports(contract_id)
        self.result["worker_metrics"] = self.worker_metrics(self.result["job_timing"])
        self.result["job_metrics_match_database"] = True
        self.proxy_boundaries()
        self.result.update(
            {
                "contract_id": contract_id,
                "first_task": task["task_id"],
                "queries": self.query_baseline(),
            }
        )
        print(
            "Review/exports passed; verifying paired database/file recovery", flush=True
        )
        self.recover(contract_id, task["task_id"], report)
        after = source_identity(REPOSITORY)
        self.result["source_unchanged"] = (
            after["manifest_sha256"] == self.result["source"]["manifest_sha256"]
        )
        require(
            self.result["source_unchanged"],
            "Source changed during verification; rerun on a stable checkout",
        )

    def cleanup(self) -> list[str]:
        errors = []
        if self.started:
            try:
                self.compose("logs", "--no-color", "--tail", "150")
            except Exception as exc:
                self.result["log_collection_error"] = str(exc)
            for helper in (self.copy_container, self.address_guard):
                try:
                    helpers = self.command(
                        "docker", "ps", "-a", "-q", "--filter", "name=^/" + helper + "$"
                    )
                    if helpers.strip():
                        self.command("docker", "rm", "-f", helper)
                except Exception as exc:
                    errors.append(str(exc))
            try:
                # Include stopped services hidden behind profiles (load worker).
                self.compose("--profile", "*", "down", "-v", "--remove-orphans")
            except Exception as exc:
                errors.append(str(exc))
        if self.restore_volume_created:
            try:
                self.command("docker", "volume", "rm", self.restore_volume)
            except Exception as exc:
                errors.append(str(exc))
        if self.subnet_probe_created:
            try:
                self.command("docker", "network", "rm", self.subnet_probe)
            except Exception as exc:
                errors.append(str(exc))
        if self.started:
            for resource, arguments in (
                ("containers", ("ps", "-a", "-q")),
                ("volumes", ("volume", "ls", "-q")),
                ("networks", ("network", "ls", "-q")),
            ):
                try:
                    remaining = self.command(
                        "docker", *arguments, "--filter",
                        "label=com.docker.compose.project=" + self.project,
                    )
                    if remaining.strip():
                        errors.append("Verification project still has " + resource)
                except Exception as exc:
                    errors.append(str(exc))
        return errors

    def run(self) -> int:
        try:
            self.verify()
            self.result["status"] = "passed"
        except Exception as exc:
            self.result.update(status="failed", error=str(exc))
        finally:
            cleanup_errors = self.cleanup()
            self.result["cleanup_errors"] = cleanup_errors
            if cleanup_errors:
                self.result["status"] = "failed"
            self.result["finished_at"] = datetime.now(timezone.utc).isoformat()
            (self.output / "result.json").write_text(
                json.dumps(self.result, indent=2), encoding="utf-8"
            )
        print(f"{self.result['status']}: {self.output / 'result.json'}", flush=True)
        return 0 if self.result["status"] == "passed" else 1


def positive(value: str) -> int:
    number = int(value)
    if number <= 0:
        raise argparse.ArgumentTypeError("must be positive")
    return number


def parser(*, include_queries: bool = True) -> argparse.ArgumentParser:
    result = argparse.ArgumentParser(description=__doc__)
    result.add_argument(
        "--output-dir", type=Path, default=REPOSITORY / "artifacts/delivery"
    )
    result.add_argument("--backend-image")
    result.add_argument("--frontend-image")
    result.add_argument("--build-receipt", type=Path, help="Validate a prior real build against source and loaded image IDs")
    result.add_argument(
        "--skip-build",
        action="store_true",
        help="Verify explicitly supplied existing images",
    )
    if include_queries:
        result.add_argument("--query-count", type=positive, default=100)
    result.add_argument("--startup-timeout", type=positive, default=180)
    result.add_argument("--review-timeout", type=positive, default=120)
    result.add_argument("--build-timeout", type=positive, default=1200)
    return result


def main() -> int:
    cli = parser()
    args = cli.parse_args()
    if args.skip_build and not (args.backend_image and args.frontend_image):
        cli.error("--skip-build requires --backend-image and --frontend-image")
    return DeliveryVerification(args).run()


if __name__ == "__main__":
    raise SystemExit(main())
