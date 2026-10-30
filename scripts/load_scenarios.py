"""Open-loop arrivals, multiple workers and bounded faults in generated stacks."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
import math
import secrets
import threading
import time
from urllib.error import HTTPError
import uuid

from alembic.config import Config
from alembic.script import ScriptDirectory
import yaml

from scripts.load_documents import MIME_TYPES, document_bytes
from scripts.load_evidence import validate_evidence
from scripts.verify_delivery import (
    REPOSITORY,
    SYNTHETIC_CONTRACT,
    require,
    source_identity,
)
from scripts.verify_load import LoadVerification, distribution


class RepresentativeLoadVerification(LoadVerification):
    def __init__(self, args):
        super().__init__(args)
        self.result["schema"] = "contract-agent-load/v2"
        config = yaml.safe_load(self.compose_file.read_text(encoding="utf-8"))
        credentials = json.loads(
            config["services"]["backend"]["environment"]["APP_API_CREDENTIALS_JSON"]
        )
        for limit, tenants in self.cases.items():
            for index in range(3, args.tenants):
                tenant = f"load-{self.project[-16:]}-b{limit}-{('long', 'short', 'retry')[index % 3]}-{index}"
                tenants.append(tenant)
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
        self.worker_services = ["worker"] + [
            f"worker-{i + 1}" for i in range(1, args.workers)
        ]
        for name in self.worker_services[1:]:
            config["services"][name] = deepcopy(config["services"]["worker"])
        for credential in credentials:
            credential["scopes"].append("metrics:read")
        for name in ["backend", *self.worker_services]:
            env = config["services"][name]["environment"]
            env.update(
                APP_API_CREDENTIALS_JSON=json.dumps(credentials),
                WORKER_TENANT_IDS=",".join(self.keys),
                VERIFY_LOAD_PROJECT=self.project,
                DATABASE_POOL_MIN_SIZE="1",
                DATABASE_POOL_MAX_SIZE=str(args.pool_size),
                JOB_LEASE_SECONDS=str(args.lease_seconds),
            )
        config["services"]["backend"]["volumes"].append(
            deepcopy(config["services"]["worker"]["volumes"][-1])
        )
        self.compose_file.write_text(
            yaml.safe_dump(config, sort_keys=False), encoding="utf-8"
        )
        self.result["parameters"].update(
            tenants=args.tenants,
            workers=args.workers,
            formats=args.formats,
            arrival_rate=args.arrival_rate,
            duration_seconds=args.duration_seconds,
            processing_delay=args.processing_delay,
            fault=args.fault,
            fault_seconds=args.fault_seconds,
            fault_after_seconds=args.fault_after_seconds,
            lease_seconds=args.lease_seconds,
            pool_size_per_process=args.pool_size,
            service_pool_connection_ceiling=(args.workers + 1) * args.pool_size,
        )
        self.active_config = None
        self.cancel_arrivals = threading.Event()

    def specs(self, tenants):
        long_text = "\n".join(
            f"第{i + 1}条 服务与验收{i}。{SYNTHETIC_CONTRACT}乙方应在三十日内交付软件并提供技术支持。"
            for i in range(self.args.long_clauses)
        )
        specs = []
        for index, tenant in enumerate(tenants):
            kind = ("long", "short", "retry")[index % 3]
            count = getattr(self.args, kind + "_jobs")
            for i in range(count):
                specs.append(
                    (tenant, kind, long_text if kind == "long" else SYNTHETIC_CONTRACT)
                )
            if kind == "retry":
                specs.append((tenant, "dead", SYNTHETIC_CONTRACT))
        if self.args.arrival_rate:
            # Balanced arrivals keep each configured tenant represented in the finite sample.
            count = math.ceil(self.args.arrival_rate * self.args.duration_seconds)
            specs = []
            for i in range(count):
                index = i % len(tenants)
                kind = ("long", "short", "retry")[index % 3]
                if kind == "retry" and (i // len(tenants)) % 4 == 3:
                    kind = "dead"
                specs.append(
                    (
                        tenants[index],
                        kind,
                        long_text if kind == "long" else SYNTHETIC_CONTRACT,
                    )
                )
        return [
            (
                tenant,
                f"{kind}-{i}.{self.args.formats[(i // len(tenants) + i % len(tenants)) % len(self.args.formats)]}",
                text,
            )
            for i, (tenant, kind, text) in enumerate(specs)
        ]

    def submit(self, spec):
        tenant, filename, text = spec
        format_name = filename.rsplit(".", 1)[1]
        data = document_bytes(text, format_name)
        boundary = "load" + uuid.uuid4().hex
        payload = (
            (
                f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{filename}"\r\n'
                f"Content-Type: {MIME_TYPES[format_name]}\r\n\r\n"
            ).encode()
            + data
            + f"\r\n--{boundary}--\r\n".encode()
        )
        started = time.perf_counter()
        record = {
            "tenant_id": tenant,
            "filename": filename,
            "format": format_name,
            "bytes": len(data),
            "source_sha256": hashlib.sha256(data).hexdigest(),
        }
        try:
            contract = self.api(
                tenant,
                "/api/contracts/upload",
                payload,
                "multipart/form-data; boundary=" + boundary,
            )
            record["contract_id"] = contract["contract_id"]
            task = self.api(
                tenant, f"/api/contracts/{contract['contract_id']}/review", b""
            )
            record.update(
                task_id=task["task_id"],
                accepted=True,
                expected_status="dead_letter"
                if filename.startswith("dead-")
                else "succeeded",
                expected_attempts=3
                if filename.startswith("dead-")
                else 2
                if filename.startswith("retry-")
                else 1,
            )
        except HTTPError as exc:
            record.update(accepted=False, http_status=exc.code)
        except Exception as exc:
            # A timeout may have committed: retain uncertainty and fail instead of retrying admission.
            record.update(accepted=False, uncertain=True, error=type(exc).__name__)
        record["submit_ms"] = (time.perf_counter() - started) * 1000
        return record

    def scheduled_submit(self, spec, origin, offset):
        remaining = origin + offset - time.monotonic()
        if self.cancel_arrivals.wait(max(0, remaining)):
            return {
                "accepted": False,
                "cancelled": True,
                "tenant_id": spec[0],
                "filename": spec[1],
            }
        dispatched = time.monotonic()
        record = self.submit(spec)
        record.update(
            scheduled_offset_seconds=offset,
            dispatched_offset_seconds=dispatched - origin,
            dispatch_lag_ms=max(0, dispatched - origin - offset) * 1000,
        )
        return record

    def evidence(self, tenants):
        raw = self.compose(
            "exec",
            "-T",
            "-e",
            "WORKER_TENANT_IDS=" + ",".join(tenants),
            "backend",
            "python",
            "-m",
            "scripts.runtime_database",
            "exec",
            "python",
            "-m",
            "scripts.load_worker_probe",
            "--snapshot",
            timeout=60,
        )
        records = [
            line.removeprefix("LOAD_EVIDENCE=")
            for line in raw.decode().splitlines()
            if line.startswith("LOAD_EVIDENCE=")
        ]
        require(len(records) == 1, "Missing tenant-scoped database evidence")
        return json.loads(records[0])

    def events(self, names):
        code = "import pathlib; " + "; ".join(
            f"print(pathlib.Path('/app/data/{name}').read_text() if pathlib.Path('/app/data/{name}').exists() else '')"
            for name in names
        )
        raw = self.compose("exec", "-T", "backend", "python", "-c", code)
        return [json.loads(line) for line in raw.decode().splitlines() if line.strip()]

    def resources(self, case):
        ids = self.compose("ps", "-q", config=self.active_config).decode().split()
        raw = self.command(
            "docker", "stats", "--no-stream", "--format", "{{json .}}", *ids, timeout=30
        )
        case["resources"].append(
            {
                "observed_at": datetime.now(timezone.utc).isoformat(),
                "containers": [json.loads(line) for line in raw.decode().splitlines()],
            }
        )
        raw = self.compose(
            "exec",
            "-T",
            "postgres",
            "psql",
            "-U",
            "contract_agent",
            "-d",
            "contract_agent_test",
            "-Atc",
            "SELECT json_build_object('client_connections', count(*), 'active', count(*) FILTER (WHERE state='active'), "
            "'idle', count(*) FILTER (WHERE state='idle')) FROM pg_stat_activity WHERE backend_type='client backend'",
        )
        case["resources"][-1]["database"] = json.loads(raw)

    def metrics(self):
        hosts = ["backend:18080"] + [f"{name}:9101" for name in self.worker_services]
        code = """
import json
from urllib.request import Request, urlopen
from prometheus_client.parser import text_string_to_metric_families
result = {}
for host in HOSTS:
    headers = {'X-API-Key': KEY} if host.startswith('backend:') else {}
    body = urlopen(Request('http://' + host + '/metrics', headers=headers), timeout=5).read().decode()
    result[host] = [{'name': s.name, 'labels': s.labels, 'value': s.value}
                    for f in text_string_to_metric_families(body) for s in f.samples
                    if s.name in {'db_pool_timeouts_total', 'db_pool_connections_total',
                                  'db_transaction_duration_seconds_sum', 'db_transaction_duration_seconds_count',
                                  'worker_inflight_jobs', 'job_queue_snapshot_errors_total'}]
print(json.dumps(result))
""".replace("HOSTS", repr(hosts)).replace("KEY", repr(next(iter(self.keys.values()))))
        deadline = time.monotonic() + 30
        while True:
            try:
                return json.loads(
                    self.compose("exec", "-T", "backend", "python", "-c", code)
                )
            except RuntimeError:
                if time.monotonic() >= deadline:
                    raise
                time.sleep(0.5)

    def configure_workers(self, limit, tenants):
        config = yaml.safe_load(self.compose_file.read_text(encoding="utf-8"))
        names = []
        for index, name in enumerate(self.worker_services):
            filename = f"load-events-b{limit}-w{index}.jsonl"
            names.append(filename)
            worker = config["services"][name]
            worker["environment"].update(
                WORKER_TENANT_IDS=",".join(tenants),
                VERIFY_LOAD_EVENTS=filename,
                VERIFY_LOAD_WORKER=name,
                VERIFY_LOAD_DELAY=str(self.args.processing_delay),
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
                worker["command"] += ["--tenant-quantum", str(self.args.tenant_quantum)]
        self.active_config = self.output / f"batch-{limit}.yml"
        self.active_config.write_text(
            yaml.safe_dump(config, sort_keys=False), encoding="utf-8"
        )
        return names

    def poll_fault(self, case, names, elapsed):
        if self.args.fault == "none" or case["fault"].get("phase") == "completed":
            return True
        if elapsed < self.args.fault_after_seconds:
            return False
        completed = self.fault_tick(case, self.events(names))
        if "paused_at" in case["fault"]:
            case["fault"].setdefault("trigger_elapsed_seconds", elapsed)
        return completed

    def fault_tick(self, case, events):
        if self.args.fault == "none":
            return True
        fault = case["fault"]
        now = time.monotonic()
        if not fault:
            accepted = {j["task_id"]: j for j in case["jobs"]}
            ready = None
            for event in reversed(events):
                if (
                    event["phase"] != "review_ready"
                    or event["attempt"] != 1
                    or event["job_id"] not in accepted
                ):
                    continue
                job = accepted[event["job_id"]]
                row = self.api(job["tenant_id"], "/api/review-jobs/" + job["task_id"])
                if row["status"] == "running" and row["attempts"] == 1:
                    ready = event
                    break
            if ready is None:
                return False
            target = (
                ready["worker"] if self.args.fault == "worker-restart" else "postgres"
            )
            container = (
                self.compose("ps", "-q", target, config=self.active_config)
                .decode()
                .strip()
            )
            require(container, "Missing fault target")
            self.command("docker", "pause", container)
            fault.update(
                target=target,
                container=container,
                task_id=ready["job_id"],
                paused_at=datetime.now(timezone.utc).isoformat(),
                monotonic=time.monotonic(),
                phase="paused",
            )
            return False
        if fault["phase"] == "paused":
            if self.args.fault == "worker-restart":
                # Wait for a real second owner to produce a durable terminal outcome.
                job = next(j for j in case["jobs"] if j["task_id"] == fault["task_id"])
                row = self.api(job["tenant_id"], "/api/review-jobs/" + job["task_id"])
                if row["attempts"] <= 1 or row["status"] != "succeeded":
                    return False
                job["reclaims"] = 1
                fault["reclaimed_attempt"] = row["attempts"]
            elif now - fault["monotonic"] < self.args.fault_seconds:
                return False
            self.command("docker", "unpause", fault["container"])
            fault.update(
                phase="resumed", resumed_at=datetime.now(timezone.utc).isoformat()
            )
        if self.args.fault == "worker-restart":
            rejection = next(
                (
                    e
                    for e in events
                    if e["phase"] == "stale_owner" and e["job_id"] == fault["task_id"]
                ),
                None,
            )
            finished = next(
                (
                    e
                    for e in events
                    if e["phase"] == "finished"
                    and e["discarded"]
                    and e["job_id"] == fault["task_id"]
                ),
                None,
            )
            if not rejection or not finished:
                return False
            require(
                rejection["transition_rejected"] and rejection["completion_rejected"],
                "Stale owner accepted",
            )
            self.compose(
                "restart", "-t", "5", fault["target"], config=self.active_config
            )
            fault.update(stale_owner_rejected=True, restarted=True)
        elif not fault.get("workers_checked"):
            # Restart only failed processes. Successful live workers retain their process metrics.
            restarted = []
            for name in self.worker_services:
                container = (
                    self.compose("ps", "-a", "-q", name, config=self.active_config)
                    .decode()
                    .strip()
                )
                state = (
                    self.command(
                        "docker", "inspect", container, "--format", "{{.State.Running}}"
                    )
                    .decode()
                    .strip()
                )
                if state != "true":
                    self.compose("start", name, config=self.active_config)
                    restarted.append(name)
            fault.update(workers_checked=True, restarted_workers=restarted)
        fault["phase"] = "completed"
        return True

    def check_isolation(self, case, tenants):
        for index, tenant in enumerate(tenants):
            foreign = next(
                j
                for j in case["jobs"]
                if j["tenant_id"] == tenants[(index + 1) % len(tenants)]
            )
            for path in (
                "/api/tasks/" + foreign["task_id"],
                f"/api/contracts/{foreign['contract_id']}/report",
            ):
                try:
                    self.api(tenant, path)
                except HTTPError as exc:
                    require(exc.code == 404, "Unexpected cross-tenant response")
                else:
                    raise RuntimeError("Cross-tenant task/report exposed")
            contract_ids = set()
            cursor = ""
            while True:
                listing = self.api(
                    tenant,
                    "/api/contracts?limit=200"
                    + ("&cursor=" + cursor if cursor else ""),
                )
                contract_ids.update(c["contract_id"] for c in listing["items"])
                cursor = listing.get("next_cursor")
                if not cursor:
                    break
            require(
                contract_ids
                == {j["contract_id"] for j in case["jobs"] if j["tenant_id"] == tenant},
                "Cross-tenant listing",
            )
        case["tenant_isolation_passed"] = True

    def scenario(self, limit, tenants):
        specs = self.specs(tenants)
        # Generate binary fixtures before executor threads or measurement starts.
        for _, filename, text in specs:
            document_bytes(text, filename.rsplit(".", 1)[1])
        names = self.configure_workers(limit, tenants)
        case = {
            "batch_limit": limit,
            "tenant_quantum": self.args.tenant_quantum,
            "jobs": [],
            "submissions": [],
            "resources": [],
            "queue_samples": [],
            "fault": {},
            "events": [],
        }
        self.result["scenarios"].append(case)
        pool = ThreadPoolExecutor(max_workers=self.args.submit_concurrency)
        self.cancel_arrivals.clear()
        futures = {}
        begun = time.monotonic()
        next_spec = 0
        last_sample = begun - self.args.sample_seconds
        fault_done = self.args.fault == "none"
        try:
            if self.args.arrival_rate:
                self.compose(
                    "up",
                    "-d",
                    "--no-deps",
                    *self.worker_services,
                    config=self.active_config,
                )
                begun = time.monotonic()
                case["arrivals_started_at"] = datetime.now(timezone.utc).isoformat()
                for index, spec in enumerate(specs):
                    offset = index / self.args.arrival_rate
                    futures[pool.submit(self.scheduled_submit, spec, begun, offset)] = (
                        spec,
                        offset,
                    )
                next_spec = len(specs)
            else:
                for spec in specs:
                    futures[pool.submit(self.submit, spec)] = (spec, 0.0)
                next_spec = len(specs)
                # Retain individual accepted and rejected submissions even when another one fails.
                for future in list(futures):
                    record = future.result()
                    case["submissions"].append(record)
                    if record["accepted"]:
                        case["jobs"].append(record)
                    futures.pop(future)
                require(
                    len(case["jobs"]) == len(specs),
                    "Backlog admission rejected or uncertain",
                )
                for job in case["jobs"]:
                    require(
                        self.api(job["tenant_id"], "/api/tasks/" + job["task_id"])[
                            "status"
                        ]
                        == "queued",
                        "Backlog not fully staged",
                    )
                self.compose(
                    "up",
                    "-d",
                    "--no-deps",
                    *self.worker_services,
                    config=self.active_config,
                )
            deadline = (
                time.monotonic() + self.args.duration_seconds + self.args.review_timeout
            )
            pending = {}
            verified = set()
            while time.monotonic() < deadline:
                now = time.monotonic()
                for future in list(futures):
                    if future.done():
                        _, scheduled = futures.pop(future)
                        record = future.result()
                        record["scheduled_offset_seconds"] = scheduled
                        case["submissions"].append(record)
                        if record["accepted"]:
                            case["jobs"].append(record)
                for job in case["jobs"]:
                    if job["task_id"] not in verified:
                        pending[job["task_id"]] = job
                if not fault_done:
                    fault_done = self.poll_fault(case, names, now - begun)
                paused_database = (
                    case["fault"].get("target") == "postgres"
                    and case["fault"].get("phase") == "paused"
                )
                if not paused_database:
                    for task_id, job in list(pending.items()):
                        task = self.api(job["tenant_id"], "/api/tasks/" + task_id)
                        if task["status"] in {"succeeded", "failed", "dead_letter"}:
                            require(
                                task["status"] == job["expected_status"],
                                "Unexpected task failure",
                            )
                            job["status"] = task["status"]
                            if task["status"] == "succeeded":
                                require(
                                    len(task["agents"]) == 4
                                    and all(
                                        a["status"] == "completed"
                                        for a in task["agents"]
                                    ),
                                    "Incomplete pipeline",
                                )
                                report = self.api(
                                    job["tenant_id"],
                                    f"/api/contracts/{job['contract_id']}/report",
                                )
                                require(
                                    report["source_sha256"] == job["source_sha256"],
                                    "Report source mismatch",
                                )
                                require(
                                    "甲方" in report["full_text"]
                                    and "付款" in report["full_text"],
                                    "Document text not parsed",
                                )
                                job["report_id"] = report["report_id"]
                            verified.add(task_id)
                            pending.pop(task_id)
                    if now - last_sample >= self.args.sample_seconds:
                        snapshot = self.evidence(tenants)
                        case["queue_samples"].append(
                            {
                                "observed_at": snapshot["observed_at"],
                                "tenants": {
                                    t: v["queue"]
                                    for t, v in snapshot["tenants"].items()
                                },
                                "files": snapshot["files"],
                            }
                        )
                        self.resources(case)
                        last_sample = time.monotonic()
                if (
                    next_spec == len(specs)
                    and not futures
                    and not pending
                    and fault_done
                ):
                    break
                time.sleep(0.2)
            else:
                raise RuntimeError("Load arrival/drain deadline exceeded")
            require(
                len(case["jobs"]) == len(specs),
                "Admission rejection or uncertain response; inspect submissions",
            )
            require(
                all(not job.get("uncertain") for job in case["submissions"]),
                "Uncertain admission",
            )
            case["admission"] = distribution(
                [j["submit_ms"] for j in case["submissions"]]
            )
            if self.args.arrival_rate:
                case["dispatch_lag"] = distribution(
                    [j["dispatch_lag_ms"] for j in case["submissions"]]
                )
            case["metrics"] = self.metrics()
        finally:
            # Always resume a paused resource before Compose shutdown or evidence collection.
            if case["fault"].get("phase") == "paused":
                self.command("docker", "unpause", case["fault"]["container"])
                case["fault"]["phase"] = "resumed_on_failure"
            self.cancel_arrivals.set()
            pool.shutdown(wait=True)
            for future in list(futures):
                record = future.result()
                case["submissions"].append(record)
                if record["accepted"]:
                    case["jobs"].append(record)
            case["admission_counts"] = {
                "planned": len(specs),
                "responses": sum(
                    not j.get("cancelled", False) for j in case["submissions"]
                ),
                "accepted": len(case["jobs"]),
                "rejected": sum("http_status" in j for j in case["submissions"]),
                "uncertain": sum(bool(j.get("uncertain")) for j in case["submissions"]),
                "cancelled": sum(bool(j.get("cancelled")) for j in case["submissions"]),
            }
            self.compose(
                "stop", "-t", "30", *self.worker_services, config=self.active_config
            )
            case["events"] = self.events(names)
            self.compose(
                "logs",
                "--no-color",
                "--tail",
                "100",
                *self.worker_services,
                config=self.active_config,
            )
        case["database"] = self.evidence(tenants)
        case["summary"] = validate_evidence(
            case["jobs"], case["events"], case["database"]
        )
        self.check_isolation(case, tenants)
        print(
            f"Verified {len(case['jobs'])} accepted jobs, {len(tenants)} tenants, {self.args.workers} workers; limit={limit}",
            flush=True,
        )

    def verify(self):
        self.start_stack()
        self.result["docker_resources"] = json.loads(
            self.command(
                "docker",
                "info",
                "--format",
                '{"cpus":{{.NCPU}},"memory_bytes":{{.MemTotal}},"os":{{json .OperatingSystem}},"architecture":{{json .Architecture}}}',
            )
        )
        self.result["worker_processes"] = self.args.workers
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
        self.result["database_max_connections"] = int(
            self.command(
                "docker",
                "exec",
                postgres,
                "psql",
                "-U",
                "contract_agent",
                "-d",
                "contract_agent_test",
                "-Atc",
                "SHOW max_connections",
            )
        )
        revision = self.command(
            "docker", "exec", postgres, "psql", "-U", "contract_agent",
            "-d", "contract_agent_test", "-Atc",
            "SELECT version_num FROM alembic_version",
        ).decode().strip()
        expected_revision = ScriptDirectory.from_config(
            Config(str(REPOSITORY / "alembic.ini"))
        ).get_current_head()
        self.result["database_revision"] = revision
        require(revision == expected_revision, "Load database schema differs from source head")
        require(
            (self.args.workers + 1) * self.args.pool_size + 5
            < self.result["database_max_connections"],
            "Service pool budget leaves insufficient database headroom",
        )
        for limit, tenants in self.cases.items():
            self.scenario(limit, tenants)
        self.result["source_unchanged"] = (
            source_identity(REPOSITORY) == self.result["source"]
        )
        require(
            self.result["source_unchanged"], "Source changed during load verification"
        )
