"""Validate accepted work against persisted tenant-scoped load evidence."""

from __future__ import annotations

from collections import Counter
from datetime import datetime

from scripts.verify_delivery import require
from scripts.verify_load import distribution


def elapsed_ms(start: str, end: str) -> float:
    value = (
        datetime.fromisoformat(end) - datetime.fromisoformat(start)
    ).total_seconds() * 1000
    require(value >= 0, "Persisted load timeline runs backwards")
    return value


def validate_evidence(jobs: list[dict], events: list[dict], snapshot: dict) -> dict:
    require(jobs, "No accepted work to verify")
    accepted = {j["task_id"]: j for j in jobs}
    require(len(accepted) == len(jobs), "Duplicate accepted task ID")
    require(all(e["job_id"] in accepted for e in events), "Foreign worker event")
    starts = [e for e in events if e["phase"] == "started"]
    finishes = [e for e in events if e["phase"] == "finished"]
    require(
        len({(e["job_id"], e["attempt"]) for e in starts}) == len(starts),
        "Attempt started more than once",
    )
    require(
        len({(e["job_id"], e["attempt"]) for e in finishes}) == len(finishes),
        "Duplicate attempt finish",
    )
    start_keys = {(e["job_id"], e["attempt"]) for e in starts}
    require(
        all((e["job_id"], e["attempt"]) in start_keys for e in finishes),
        "Finish without start",
    )
    require(
        not any(e["phase"] == "observation_failed" for e in events),
        "Incomplete attempt observation",
    )
    per_tenant = {}
    per_format = {}
    persisted_ids = set()
    terminal_times = []
    enqueue_times = []
    for tenant_id, data in snapshot["tenants"].items():
        expected = {k: j for k, j in accepted.items() if j["tenant_id"] == tenant_id}
        rows = {j["task_id"]: j for j in data["jobs"]}
        require(
            rows.keys() == expected.keys(),
            "Accepted tasks missing or foreign persisted tasks",
        )
        persisted_ids.update(rows)
        successes = {k: row for k, row in rows.items() if row["status"] == "succeeded"}
        report_ids = [row["report_id"] for row in successes.values()]
        require(len(set(report_ids)) == len(report_ids), "Report reused across tasks")
        require(
            set(data["reports"]) == set(report_ids),
            "Missing or orphan effective reports",
        )
        job_audits = Counter(
            a["resource_id"] for a in data["audits"] if a["action"] == "job.succeeded"
        )
        report_audits = Counter(
            a["detail"].get("job_id")
            for a in data["audits"]
            if a["action"] == "report.create"
        )
        require(
            job_audits == Counter({k: 1 for k in successes}),
            "Duplicate or missing success audit",
        )
        require(report_audits == job_audits, "Duplicate or missing report audit")
        metrics = {"queue": [], "completion": [], "processing": [], "firsts": []}
        for task_id, row in rows.items():
            job = expected[task_id]
            require(
                row["status"] == job["expected_status"], "Unexpected terminal outcome"
            )
            task_starts = [e for e in starts if e["job_id"] == task_id]
            require(
                all(e["tenant_id"] == tenant_id for e in task_starts),
                "Attempt tenant mismatch",
            )
            require(
                sorted(e["attempt"] for e in task_starts)
                == list(range(1, row["attempts"] + 1)),
                "Lost claim or wrong attempt sequence",
            )
            require(
                row["attempts"] == job["expected_attempts"] + job.get("reclaims", 0),
                "Unexpected retries",
            )
            require(
                row["cycle_attempts"] == row["attempts"],
                "Timing cycle lost during recovery",
            )
            task_finishes = [e for e in finishes if e["job_id"] == task_id]
            require(
                all(
                    e["discarded"]
                    or e["attempt"] == row["attempts"]
                    or e["status"] == "queued"
                    for e in task_finishes
                ),
                "Intermediate attempt did not requeue",
            )
            committed = [
                e
                for e in task_finishes
                if not e["discarded"] and e["status"] in {"succeeded", "dead_letter"}
            ]
            require(len(committed) == 1, "Missing or duplicate terminal attempt")
            require(
                all(
                    (e["job_id"], e["attempt"])
                    in {(f["job_id"], f["attempt"]) for f in finishes}
                    for e in task_starts
                ),
                "Unaccounted interrupted attempt",
            )
            queue = elapsed_ms(row["enqueued_at"], row["first_started_at"])
            completion = elapsed_ms(row["enqueued_at"], row["completed_at"])
            require(completion >= queue, "Completion precedes first claim")
            metrics["queue"].append(queue)
            metrics["completion"].append(completion)
            metrics["processing"].append(sum(e["duration_ms"] for e in task_finishes))
            metrics["firsts"].append(row["first_started_at"])
            format_values = per_format.setdefault(
                job["format"], {"queue": [], "completion": []}
            )
            format_values["queue"].append(queue)
            format_values["completion"].append(completion)
            enqueue_times.append(row["enqueued_at"])
            terminal_times.append(row["completed_at"])
            job["persisted"] = row
        require(
            data["queue"]["queued"] == data["queue"]["running"] == 0, "Unfinished queue"
        )
        per_tenant[tenant_id] = {
            name: distribution(metrics[name])
            for name in ("queue", "completion", "processing")
        }
        per_tenant[tenant_id].update(
            jobs=len(rows), first_started_at=min(metrics["firsts"])
        )
    require(persisted_ids == accepted.keys(), "Accepted tenant missing from evidence")
    origin = min(t["first_started_at"] for t in per_tenant.values())
    for metrics in per_tenant.values():
        metrics["first_service_ms"] = elapsed_ms(origin, metrics["first_started_at"])
    seconds = elapsed_ms(min(enqueue_times), max(terminal_times)) / 1000
    return {
        "accepted": len(jobs),
        "succeeded": sum(j["expected_status"] == "succeeded" for j in jobs),
        "expected_dead_letters": sum(
            j["expected_status"] == "dead_letter" for j in jobs
        ),
        "attempts": len(starts),
        "safe_reclaims": sum(j.get("reclaims", 0) for j in jobs),
        "workers_with_attempts": dict(
            Counter(e.get("worker", "unknown") for e in starts)
        ),
        "discarded_attempts": sum(e["discarded"] for e in finishes),
        "failed_attempts": sum(
            not e["discarded"] and e["status"] != "succeeded" for e in finishes
        ),
        "unexpected_terminal_errors": 0,
        "lost_tasks": 0,
        "duplicate_effective_reports": 0,
        "window_seconds": seconds,
        "jobs_per_second": len(jobs) / seconds if seconds else 0,
        "tenants": per_tenant,
        "formats": {
            key: {name: distribution(values) for name, values in fields.items()}
            for key, fields in per_format.items()
        },
        "worst_tenant_queue_p95_ms": max(
            t["queue"]["p95_ms"] for t in per_tenant.values()
        ),
    }
