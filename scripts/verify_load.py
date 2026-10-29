"""Measure isolated multi-tenant backlog, long reviews and controlled retries.

Run: python -m scripts.verify_load
No deployment URL is accepted. All contracts, credentials, tenants and Docker
resources are generated. LLM/RAG are disabled; results are not a production SLO.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import hashlib
import json
import secrets
import statistics
import time
from urllib.error import HTTPError
from urllib.request import Request, urlopen
import uuid

import yaml

from scripts.verify_delivery import (
    DeliveryVerification,
    REPOSITORY,
    SYNTHETIC_CONTRACT,
    parser as delivery_parser,
    positive,
    require,
    source_identity,
)


def distribution(values: list[float]) -> dict:
    require(values, "Cannot summarize empty measurements")
    return {
        "count": len(values),
        "p50_ms": statistics.median(values),
        "p95_ms": sorted(values)[max(0, (len(values) * 95 + 99) // 100 - 1)],
        "max_ms": max(values),
    }


def summarize(events: list[dict], jobs: list[dict]) -> dict:
    require(events, "Worker produced no attempt events")
    by_job = {}
    for event in events:
        by_job.setdefault(event["job_id"], []).append(event)
    require(
        set(by_job) == {job["task_id"] for job in jobs},
        "Missing or foreign worker events",
    )
    origin = min(datetime.fromisoformat(e["started_at"]) for e in events)
    end = max(datetime.fromisoformat(e["finished_at"]) for e in events)
    tenants = {}
    for job in jobs:
        attempts = sorted(by_job[job["task_id"]], key=lambda e: e["attempt"])
        require(
            all(e["tenant_id"] == job["tenant_id"] for e in attempts),
            "Worker event tenant mismatch",
        )
        require(
            [e["attempt"] for e in attempts]
            == list(range(1, job["expected_attempts"] + 1)),
            "Unexpected attempt sequence",
        )
        require(
            all(e["status"] == "queued" for e in attempts[:-1]),
            "Retry did not return to the queue",
        )
        require(
            attempts[-1]["status"] == job["expected_status"],
            "Unexpected terminal outcome",
        )
        tenant = tenants.setdefault(
            job["tenant_id"],
            {"queue": [], "completion": [], "processing": [], "starts": [], "jobs": 0},
        )
        start = datetime.fromisoformat(attempts[0]["started_at"])
        created = datetime.fromisoformat(attempts[0]["created_at"])
        finished = datetime.fromisoformat(attempts[-1]["finished_at"])
        tenant["queue"].append((start - created).total_seconds() * 1000)
        tenant["completion"].append((finished - created).total_seconds() * 1000)
        tenant["processing"].append(sum(e["duration_ms"] for e in attempts))
        tenant["starts"].append((start - origin).total_seconds() * 1000)
        tenant["jobs"] += 1
    per_tenant = {
        key: {
            "jobs": value["jobs"],
            "queue": distribution(value["queue"]),
            "completion": distribution(value["completion"]),
            "processing": distribution(value["processing"]),
            "first_service_ms": min(value["starts"]),
        }
        for key, value in tenants.items()
    }
    failures = sum(e["status"] != "succeeded" for e in events)
    seconds = (end - origin).total_seconds()
    longest = streak = 0
    previous = None
    for event in sorted(events, key=lambda e: e["started_at"]):
        streak = streak + 1 if event["tenant_id"] == previous else 1
        longest = max(longest, streak)
        previous = event["tenant_id"]
    return {
        "tenants": per_tenant,
        "attempts": len(events),
        "failed_attempts": failures,
        "failed_attempt_rate": failures / len(events),
        "expected_dead_letters": sum(
            j["expected_status"] == "dead_letter" for j in jobs
        ),
        "unexpected_terminal_errors": 0,
        "drain_seconds": seconds,
        "jobs_per_second": len(jobs) / seconds if seconds else 0,
        "max_consecutive_attempts": longest,
        "first_service_spread_ms": max(
            t["first_service_ms"] for t in per_tenant.values()
        ),
    }


class LoadVerification(DeliveryVerification):
    def __init__(self, args):
        super().__init__(args)
        self.result.update(schema="contract-agent-load/v1", scenarios=[])
        self.cases = {}
        self.keys = {}
        credentials = []
        for limit in args.batch_limits:
            tenants = [
                f"load-{self.project[-16:]}-b{limit}-{kind}"
                for kind in ("long", "short", "retry")
            ]
            self.cases[limit] = tenants
            for tenant in tenants:
                key = secrets.token_urlsafe(24)
                self.keys[tenant] = key
                credentials.append(
                    {
                        "credential_id": tenant,
                        "actor_id": "load-client",
                        "tenant_id": tenant,
                        "roles": ["automation"],
                        "scopes": ["contract:review", "report:read", "job:read"],
                        "key_sha256": hashlib.sha256(key.encode()).hexdigest(),
                    }
                )
        config = yaml.safe_load(self.compose_file.read_text(encoding="utf-8"))
        for name in ("backend", "worker"):
            config["services"][name]["environment"].update(
                {
                    "APP_API_CREDENTIALS_JSON": json.dumps(credentials),
                    "JOB_RETRY_BASE_SECONDS": "0.2",
                    "JOB_RETRY_MAX_SECONDS": "0.2",
                    "JOB_RETRY_JITTER_RATIO": "0",
                    "JOB_MAX_ATTEMPTS": "3",
                    "WORKER_TENANT_IDS": ",".join(self.keys),
                }
            )
        worker = config["services"]["worker"]
        worker["profiles"] = ["load-worker"]
        worker["environment"].update({"VERIFY_LOAD_PROJECT": self.project})
        worker["volumes"].append(
            {
                "type": "bind",
                "source": str(REPOSITORY / "scripts/load_worker_probe.py"),
                "target": "/app/scripts/load_worker_probe.py",
                "read_only": True,
            }
        )
        self.compose_file.write_text(
            yaml.safe_dump(config, sort_keys=False), encoding="utf-8"
        )
        self.result["parameters"] = {
            "batch_limits": args.batch_limits,
            "long_jobs": args.long_jobs,
            "short_jobs": args.short_jobs,
            "retry_jobs": args.retry_jobs,
            "long_clauses": args.long_clauses,
            "poll_seconds": 0.2,
            "tenant_quantum": args.tenant_quantum,
            "injection": "retry-* times out on attempt 1; dead-* times out on every attempt",
        }

    def api(self, tenant: str, path: str, data=None, content_type=None):
        headers = {"X-API-Key": self.keys[tenant]}
        if content_type:
            headers["Content-Type"] = content_type
        with urlopen(
            Request(self.base_url + path, data=data, headers=headers), timeout=30
        ) as response:
            return json.load(response)

    def submit(self, spec: tuple[str, str, str]) -> dict:
        tenant, filename, text = spec
        boundary = "load" + uuid.uuid4().hex
        payload = (
            f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{filename}"\r\n'
            f"Content-Type: text/plain\r\n\r\n{text}\r\n--{boundary}--\r\n"
        ).encode()
        started = time.perf_counter()
        contract = self.api(
            tenant,
            "/api/contracts/upload",
            payload,
            "multipart/form-data; boundary=" + boundary,
        )
        task = self.api(tenant, f"/api/contracts/{contract['contract_id']}/review", b"")
        return {
            "tenant_id": tenant,
            "contract_id": contract["contract_id"],
            "task_id": task["task_id"],
            "filename": filename,
            "bytes": len(text.encode()),
            "source_sha256": hashlib.sha256(text.encode()).hexdigest(),
            "submit_ms": (time.perf_counter() - started) * 1000,
            "expected_status": "dead_letter"
            if filename.startswith("dead-")
            else "succeeded",
            "expected_attempts": 3
            if filename.startswith("dead-")
            else 2
            if filename.startswith("retry-")
            else 1,
        }

    def scenario(self, limit: int, tenants: list[str]) -> None:
        long_text = "\n".join(
            f"第{i + 1}条 服务与验收{i}。{SYNTHETIC_CONTRACT}乙方应在三十日内交付软件并提供技术支持。"
            for i in range(self.args.long_clauses)
        )
        specs = (
            [
                (tenants[0], f"long-{i}.txt", long_text)
                for i in range(self.args.long_jobs)
            ]
            + [
                (tenants[1], f"short-{i}.txt", SYNTHETIC_CONTRACT)
                for i in range(self.args.short_jobs)
            ]
            + [
                (tenants[2], f"retry-{i}.txt", SYNTHETIC_CONTRACT)
                for i in range(self.args.retry_jobs)
            ]
            + [(tenants[2], "dead-0.txt", SYNTHETIC_CONTRACT)]
        )
        case = {"batch_limit": limit, "jobs": [], "events": []}
        case["tenant_quantum"] = self.args.tenant_quantum
        self.result["scenarios"].append(case)
        with ThreadPoolExecutor(max_workers=4) as pool:
            # Save each result as it arrives so failed admission retains evidence.
            case["jobs"].extend(pool.map(self.submit, specs))
        for job in case["jobs"]:
            require(
                self.api(job["tenant_id"], "/api/tasks/" + job["task_id"])["status"]
                == "queued",
                "Backlog was not fully staged",
            )
        case["admission"] = distribution([j["submit_ms"] for j in case["jobs"]])
        config = yaml.safe_load(self.compose_file.read_text(encoding="utf-8"))
        worker = config["services"]["worker"]
        events_name = f"load-events-b{limit}.jsonl"
        worker["environment"].update(
            WORKER_TENANT_IDS=",".join(tenants), VERIFY_LOAD_EVENTS=events_name
        )
        worker["command"] = [
            "python",
            "-m",
            "scripts.runtime_database",
            "exec",
            "python",
            "-m",
            "scripts.load_worker_probe",
            "--limit",
            str(limit),
            "--poll-seconds",
            "0.2",
        ]
        if self.args.tenant_quantum is not None:
            worker["command"].extend(
                ["--tenant-quantum", str(self.args.tenant_quantum)]
            )
        config_file = self.output / f"batch-{limit}.yml"
        config_file.write_text(
            yaml.safe_dump(config, sort_keys=False), encoding="utf-8"
        )
        print(
            f"Draining {len(specs)} queued jobs across 3 tenants; limit={limit}",
            flush=True,
        )
        try:
            self.compose("up", "-d", "--no-deps", "worker", config=config_file)
            pending = {j["task_id"]: j for j in case["jobs"]}
            deadline = time.monotonic() + self.args.review_timeout
            while pending and time.monotonic() < deadline:
                for task_id, job in list(pending.items()):
                    task = self.api(job["tenant_id"], "/api/tasks/" + task_id)
                    if task["status"] in {"succeeded", "failed", "dead_letter"}:
                        job["status"] = task["status"]
                        require(
                            task["status"] == job["expected_status"],
                            "Unexpected task failure",
                        )
                        if task["status"] == "succeeded":
                            require(
                                len(task["agents"]) == 4
                                and all(
                                    a["status"] == "completed" for a in task["agents"]
                                ),
                                "Incomplete review pipeline",
                            )
                            report = self.api(
                                job["tenant_id"],
                                f"/api/contracts/{job['contract_id']}/report",
                            )
                            require(
                                report["source_sha256"] == job["source_sha256"],
                                "Report source mismatch",
                            )
                        pending.pop(task_id)
                if pending:
                    time.sleep(0.2)
            require(not pending, "Load drain deadline exceeded")
        finally:
            self.compose("stop", "-t", "30", "worker", config=config_file)
            self.compose(
                "logs", "--no-color", "--tail", "100", "worker", config=config_file
            )
            backend = self.compose("ps", "-q", "backend").decode().strip()
            raw = self.command(
                "docker", "exec", backend, "cat", "/app/data/" + events_name
            )
            case["events"] = [json.loads(line) for line in raw.decode().splitlines()]
        case["summary"] = summarize(case["events"], case["jobs"])
        for index, tenant in enumerate(tenants):
            foreign = next(
                j for j in case["jobs"] if j["tenant_id"] == tenants[(index + 1) % 3]
            )
            for path in (
                "/api/tasks/" + foreign["task_id"],
                f"/api/contracts/{foreign['contract_id']}/report",
            ):
                try:
                    self.api(tenant, path)
                except HTTPError as exc:
                    require(
                        exc.code == 404,
                        "Cross-tenant lookup returned unexpected status",
                    )
                else:
                    raise RuntimeError("Cross-tenant task/report exposed")
            listing = self.api(tenant, "/api/contracts?limit=200")
            require(
                {c["contract_id"] for c in listing["items"]}
                == {j["contract_id"] for j in case["jobs"] if j["tenant_id"] == tenant},
                "Cross-tenant contract listing",
            )
        case["tenant_isolation_passed"] = True

    def verify(self) -> None:
        self.start_stack()
        self.result["docker_resources"] = json.loads(
            self.command(
                "docker",
                "info",
                "--format",
                '{"cpus":{{.NCPU}},"memory_bytes":{{.MemTotal}},"os":{{json .OperatingSystem}},"architecture":{{json .Architecture}}}',
            )
        )
        self.result["worker_processes"] = 1
        postgres = self.compose("ps", "-q", "postgres").decode().strip()
        sql = (
            "INSERT INTO tenants (tenant_id, display_name) VALUES "
            + ",".join(f"('{t}','{t}')" for t in self.keys)
            + ";"
        )
        self.command(
            "docker",
            "exec",
            "-i",
            postgres,
            "psql",
            "-U",
            "contract_agent",
            "-d",
            "contract_agent_test",
            "-v",
            "ON_ERROR_STOP=1",
            data=sql.encode(),
        )
        for limit, tenants in self.cases.items():
            self.scenario(limit, tenants)
        after = source_identity(REPOSITORY)
        self.result["source_unchanged"] = (
            after["manifest_sha256"] == self.result["source"]["manifest_sha256"]
        )
        require(
            self.result["source_unchanged"], "Source changed during load verification"
        )


def parser():
    cli = delivery_parser(include_queries=False)
    cli.description = __doc__
    cli.set_defaults(output_dir=REPOSITORY / "artifacts/load", review_timeout=300)
    cli.add_argument("--batch-limits", type=positive, nargs="+", default=[10, 1])
    cli.add_argument("--long-jobs", type=positive, default=8)
    cli.add_argument("--short-jobs", type=positive, default=4)
    cli.add_argument("--retry-jobs", type=positive, default=3)
    cli.add_argument("--long-clauses", type=positive, default=60)
    cli.add_argument(
        "--tenant-quantum", type=positive, help="opt into worker tenant interleaving"
    )
    return cli


def main() -> int:
    cli = parser()
    args = cli.parse_args()
    if args.skip_build and not (args.backend_image and args.frontend_image):
        cli.error("--skip-build requires both explicit images")
    if len(set(args.batch_limits)) != len(args.batch_limits):
        cli.error("batch limits must be unique")
    return LoadVerification(args).run()


if __name__ == "__main__":
    raise SystemExit(main())
