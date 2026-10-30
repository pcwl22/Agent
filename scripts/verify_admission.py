"""Verify tenant admission using real isolated images, HTTP, RLS and workers.

Run: python -m scripts.verify_admission
Accepts no deployment URL or existing database. All project resources are removed.
"""

from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import secrets
import time
from urllib.error import HTTPError
from urllib.request import Request, urlopen
import uuid

import yaml

from scripts.verify_delivery import (
    DeliveryVerification,
    REPOSITORY,
    SYNTHETIC_CONTRACT,
    parser,
    require,
    source_identity,
)


class AdmissionVerification(DeliveryVerification):
    def __init__(self, args):
        super().__init__(args)
        self.result.update(schema="contract-agent-admission/v1", submissions=[])
        self.tenants = [
            f"admission-{self.project[-16:]}-{kind}" for kind in ("first", "second")
        ]
        self.keys = {tenant: secrets.token_urlsafe(24) for tenant in self.tenants}
        credentials = [
            {
                "credential_id": tenant,
                "actor_id": "admission-client",
                "tenant_id": tenant,
                "roles": ["automation"],
                "scopes": ["contract:review", "report:read", "job:read"],
                "key_sha256": hashlib.sha256(key.encode()).hexdigest(),
            }
            for tenant, key in self.keys.items()
        ]
        config = yaml.safe_load(self.compose_file.read_text(encoding="utf-8"))
        for name in ("backend", "worker"):
            config["services"][name]["environment"].update(
                APP_API_CREDENTIALS_JSON=json.dumps(credentials),
                WORKER_TENANT_IDS=",".join(self.tenants),
                JOB_TENANT_MAX_INFLIGHT="2",
                JOB_ADMISSION_RETRY_AFTER_SECONDS="5",
            )
        config["services"]["worker"]["profiles"] = ["admission-worker"]
        self.compose_file.write_text(
            yaml.safe_dump(config, sort_keys=False), encoding="utf-8"
        )
        self.result["parameters"] = {
            "tenants": 2,
            "limit_per_tenant": 2,
            "concurrent_submissions_per_tenant": 8,
        }

    def call(self, tenant, path, data=None, content_type=None, key=None):
        headers = {"X-API-Key": self.keys[tenant]}
        if content_type:
            headers["Content-Type"] = content_type
        if key is not None:
            headers["Idempotency-Key"] = key
        try:
            response = urlopen(
                Request(self.base_url + path, data=data, headers=headers), timeout=30
            )
        except HTTPError as exc:
            response = exc
        with response:
            return response.code, json.load(response), dict(response.headers)

    def upload(self, tenant, index):
        filename = f"admission-{index}.txt"
        boundary = "admission" + uuid.uuid4().hex
        data = (
            f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{filename}"\r\n'
            f"Content-Type: text/plain\r\n\r\n{SYNTHETIC_CONTRACT}\r\n--{boundary}--\r\n"
        ).encode()
        status, contract, _ = self.call(
            tenant,
            "/api/contracts/upload",
            data,
            "multipart/form-data; boundary=" + boundary,
        )
        require(status == 201, "Synthetic contract upload failed")
        return {
            "tenant": tenant,
            "contract_id": contract["contract_id"],
            "key": f"intent-{index}",
        }

    def review(self, record):
        code, body, headers = self.call(
            record["tenant"],
            f"/api/contracts/{record['contract_id']}/review",
            b"",
            key=record["key"],
        )
        record.update(code=code, response=body)
        if code == 429:
            require(
                body.get("code") == "job_queue_full", "Capacity rejection code missing"
            )
            require(
                next(
                    (v for k, v in headers.items() if k.lower() == "retry-after"), None
                )
                == "5",
                "Capacity retry hint missing",
            )
        else:
            require(code == 202, "Unexpected admission outcome")
        return record

    def census(self):
        code = """
import json
from pathlib import Path
from app.runtime import get_store, close_store
from app.config import settings
root = get_store()
result = {}
try:
    for tenant in TENANTS:
        store = root.for_tenant(tenant)
        try:
            with store._connect() as conn, conn.cursor() as cur:
                cur.execute("SELECT job_id, status, report_id FROM review_jobs ORDER BY job_id")
                jobs = cur.fetchall()
                cur.execute("SELECT task_id, contract_id FROM contract_task_links ORDER BY task_id")
                links = cur.fetchall()
                cur.execute("SELECT count(*) FROM audit_logs WHERE action='job.create'")
                creates = cur.fetchone()[0]
                cur.execute("SELECT count(*) FROM reports")
                reports = cur.fetchone()[0]
            result[tenant] = {'jobs': jobs, 'links': links, 'job_create_audits': creates, 'reports': reports}
        finally:
            store.close()
    result['payload_count'] = len([p for p in (Path(settings.report_store_dir)/'job_payloads').rglob('*') if p.is_file()])
    print('ADMISSION_EVIDENCE=' + json.dumps(result))
finally:
    close_store()
""".replace("TENANTS", repr(self.tenants))
        raw = self.compose(
            "exec",
            "-T",
            "backend",
            "python",
            "-m",
            "scripts.runtime_database",
            "exec",
            "python",
            "-c",
            code,
        )
        lines = [
            s.removeprefix("ADMISSION_EVIDENCE=")
            for s in raw.decode().splitlines()
            if s.startswith("ADMISSION_EVIDENCE=")
        ]
        require(len(lines) == 1, "Missing RLS admission evidence")
        return json.loads(lines[0])

    def drain(self, records):
        self.compose("up", "-d", "--no-deps", "worker")
        deadline = time.monotonic() + self.args.review_timeout
        pending = list(records)
        while pending and time.monotonic() < deadline:
            for record in list(pending):
                _, job, _ = self.call(
                    record["tenant"],
                    "/api/review-jobs/" + record["response"]["task_id"],
                )
                require(
                    job["status"] not in {"failed", "dead_letter"},
                    "Accepted task failed",
                )
                if job["status"] == "succeeded":
                    pending.remove(record)
            if pending:
                time.sleep(0.2)
        require(not pending, "Admitted jobs did not finish")
        self.compose("stop", "worker")

    def verify(self):
        self.start_stack()
        sql = (
            "INSERT INTO tenants (tenant_id, display_name) VALUES "
            + ",".join(f"('{t}','{t}')" for t in self.tenants)
            + ";"
        )
        self.compose(
            "exec",
            "-T",
            "postgres",
            "psql",
            "-U",
            "contract_agent",
            "-d",
            "contract_agent_test",
            "-c",
            sql,
        )
        records = [
            self.upload(tenant, index) for tenant in self.tenants for index in range(8)
        ]
        # Submitted contracts are independent records and must survive a queue rejection.
        with ThreadPoolExecutor(max_workers=8) as pool:
            self.result["submissions"] = list(pool.map(self.review, records))
        accepted = [r for r in records if r["code"] == 202]
        rejected = [r for r in records if r["code"] == 429]
        require(
            len(accepted) == 4 and len(rejected) == 12,
            "Concurrent capacity exceeded or wrongly rejected",
        )
        for tenant in self.tenants:
            require(
                sum(r["tenant"] == tenant for r in accepted) == 2,
                "Tenant did not retain its own capacity",
            )
            _, listing, _ = self.call(tenant, "/api/contracts?limit=200")
            require(
                len(listing["items"]) == 8, "Rejected admission lost uploaded contracts"
            )
        staged = self.census()
        require(staged["payload_count"] == 4, "Rejected jobs left payloads")
        for tenant in self.tenants:
            data = staged[tenant]
            require(
                len(data["jobs"])
                == len(data["links"])
                == data["job_create_audits"]
                == 2,
                "Admission did not commit atomically",
            )
        self.result["staged"] = staged
        original = accepted[0]
        for _ in range(3):
            replay = self.review(dict(original))
            require(
                replay["response"]["task_id"] == original["response"]["task_id"],
                "Full queue replay created another job",
            )
        conflict, _, _ = self.call(
            original["tenant"],
            f"/api/contracts/{original['contract_id']}/review?review_perspective=party_a",
            b"",
            key=original["key"],
        )
        require(conflict == 409, "Full queue masked idempotency conflict")
        self.compose("restart", "backend")
        self.wait_live()
        require(
            self.review(dict(rejected[0]))["code"] == 429,
            "API restart lost persisted quota",
        )
        require(
            self.review(dict(original))["response"]["task_id"]
            == original["response"]["task_id"],
            "API restart lost idempotency",
        )
        self.result["restart_preserved_capacity"] = True
        self.drain(accepted)
        for record in accepted:
            status, report, _ = self.call(
                record["tenant"], f"/api/contracts/{record['contract_id']}/report"
            )
            require(
                status == 200
                and report["source_sha256"]
                == hashlib.sha256(SYNTHETIC_CONTRACT.encode()).hexdigest(),
                "Admitted report source changed",
            )
        # Same previously rejected keys can now create jobs: no placeholder or leaked slot.
        released = [
            self.review(dict(next(r for r in rejected if r["tenant"] == tenant)))
            for tenant in self.tenants
        ]
        require(
            all(r["code"] == 202 for r in released),
            "Completed tasks did not release quota",
        )
        after = self.census()
        require(
            after["payload_count"] == 2,
            "Completed payload cleanup or rejected payload cleanup failed",
        )
        for tenant in self.tenants:
            data = after[tenant]
            require(
                len(data["jobs"])
                == len(data["links"])
                == data["job_create_audits"]
                == 3
                and data["reports"] == 2,
                "Released capacity caused inconsistent persistence",
            )
            foreign = next(r for r in accepted if r["tenant"] != tenant)
            require(
                self.call(tenant, "/api/review-jobs/" + foreign["response"]["task_id"])[
                    0
                ]
                == 404,
                "Foreign tenant task exposed",
            )
        self.result.update(
            after_release=after,
            accepted_initial=4,
            rejected_initial=12,
            accepted_after_release=2,
            idempotency_passed=True,
            tenant_isolation_passed=True,
            atomic_persistence_passed=True,
        )
        self.drain(released)
        final = self.census()
        require(final["payload_count"] == 0, "Successful job payloads were not cleaned")
        for tenant in self.tenants:
            require(
                final[tenant]["reports"] == 3
                and all(j[1] == "succeeded" for j in final[tenant]["jobs"]),
                "Final admitted task/report census differs",
            )
        self.result.update(final=final, succeeded=6)
        self.result["source_unchanged"] = (
            source_identity(REPOSITORY)["manifest_sha256"]
            == self.result["source"]["manifest_sha256"]
        )
        require(
            self.result["source_unchanged"],
            "Source changed during admission verification",
        )


def main():
    cli = parser(include_queries=False)
    cli.description = __doc__
    cli.set_defaults(output_dir=REPOSITORY / "artifacts/admission")
    args = cli.parse_args()
    if args.skip_build and not (args.backend_image and args.frontend_image):
        cli.error("--skip-build requires both explicit images")
    return AdmissionVerification(args).run()


if __name__ == "__main__":
    raise SystemExit(main())
