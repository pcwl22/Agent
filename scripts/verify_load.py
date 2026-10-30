"""Measure isolated multi-tenant backlog, long reviews and controlled retries.

Run: python -m scripts.verify_load
No deployment URL is accepted. All contracts, credentials, tenants and Docker
resources are generated. LLM/RAG are disabled; results are not a production SLO.
"""

from __future__ import annotations

from datetime import datetime
import argparse
import hashlib
import json
import math
import secrets
import statistics
from urllib.request import Request, urlopen

import yaml

from scripts.verify_delivery import (
    DeliveryVerification,
    REPOSITORY,
    parser as delivery_parser,
    positive,
    require,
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
    cli.add_argument("--tenants", type=positive, default=3)
    cli.add_argument("--workers", type=positive, default=1)
    cli.add_argument(
        "--formats", nargs="+", choices=("txt", "pdf", "docx"), default=["txt"]
    )
    cli.add_argument(
        "--arrival-rate",
        type=non_negative_float,
        default=0,
        help="offered jobs/second; 0 stages a backlog",
    )
    cli.add_argument("--duration-seconds", type=positive, default=60)
    cli.add_argument("--submit-concurrency", type=positive, default=4)
    cli.add_argument("--processing-delay", type=non_negative_float, default=0)
    cli.add_argument("--sample-seconds", type=positive, default=10)
    cli.add_argument("--pool-size", type=positive, default=4)
    cli.add_argument("--lease-seconds", type=positive, default=12)
    cli.add_argument(
        "--fault", choices=("none", "worker-restart", "database-outage"), default="none"
    )
    cli.add_argument("--fault-seconds", type=positive, default=3)
    cli.add_argument(
        "--fault-after-seconds", type=non_negative_float, default=0,
        help="Wait this many seconds after sustained arrivals start before injecting a fault",
    )
    return cli


def non_negative_float(value: str) -> float:
    number = float(value)
    if not math.isfinite(number) or number < 0:
        raise argparse.ArgumentTypeError("must be finite and non-negative")
    return number


def validate_args(cli, args):
    if not 3 <= args.tenants <= 50 or args.workers > 8:
        cli.error("use 3..50 tenants and 1..8 workers")
    if args.pool_size > 20 or args.submit_concurrency > 32:
        cli.error("pool size must be <=20 and submit concurrency <=32")
    if len(set(args.formats)) != len(args.formats):
        cli.error("formats must be unique")
    if args.arrival_rate:
        count = math.ceil(args.arrival_rate * args.duration_seconds)
        if not max(args.tenants, len(args.formats)) <= count <= 20000:
            cli.error(
                "sustained sample must cover all tenants/formats and contain <=20000 jobs"
            )
    elif (
        args.tenants * (max(args.long_jobs, args.short_jobs, args.retry_jobs) + 1)
        > 20000
    ):
        cli.error("backlog sample must contain <=20000 jobs")
    if args.fault != "none" and args.processing_delay < 3:
        cli.error("faults require --processing-delay >=3 to observe an active review")
    if args.fault_after_seconds and (
        args.fault == "none" or not args.arrival_rate
        or args.fault_after_seconds >= args.duration_seconds
    ):
        cli.error("delayed faults require sustained arrivals and a delay shorter than their duration")
    if args.fault == "worker-restart" and args.workers < 2:
        cli.error("worker restart fault requires at least two workers")
    if args.fault == "database-outage" and args.fault_seconds * 2 >= args.lease_seconds:
        cli.error("short database outage must be less than half the lease duration")


def main() -> int:
    cli = parser()
    args = cli.parse_args()
    if args.skip_build and not (args.backend_image and args.frontend_image):
        cli.error("--skip-build requires both explicit images")
    if len(set(args.batch_limits)) != len(args.batch_limits):
        cli.error("batch limits must be unique")
    validate_args(cli, args)
    from scripts.load_scenarios import RepresentativeLoadVerification

    return RepresentativeLoadVerification(args).run()


if __name__ == "__main__":
    raise SystemExit(main())
