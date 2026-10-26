"""Read-only export of a terminal controller pilot; no provider or gold reads."""

import argparse
import json
import shutil
import sqlite3
from collections import Counter
from pathlib import Path

from app.verification.baseline import digest
from app.verification.durable_runner import atomic_json
from app.verification.request_journal import fingerprint, writer_lock


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def require(condition, message):
    if not condition:
        raise ValueError(message)


def collect(root):
    with writer_lock(root / "plan.lock"):
        result, plan = read(root / "result.json"), read(root / "plan.json")
        require(
            digest(root / "plan.json")
            == read(root / "prepared.json")["plan_sha256"]
            == result["plan_sha256"],
            "plan hash differs",
        )
        audit = result["audit"]
        require(
            audit == read(root / "analysis/summary.json"), "published audit differs"
        )
        record = read(root / "run/experiment.json")
        require(
            result["collection"] == read(root / "collection.json"), "collection differs"
        )
        require(
            record["status"] == audit["status"] == result["collection"]["status"],
            "terminal statuses differ",
        )
        require(
            record["status"] in {"finished", "stopped", "blocked", "interrupted"},
            "collection still running",
        )
        for name, sha in plan["sources"].items():
            require(digest(root / "code" / name) == sha, "frozen source differs")
        for filename, field in (
            ("journal.sqlite3", "journal_sha256"),
            ("protocol.json", "protocol_sha256"),
        ):
            require(
                digest(root / "run" / filename)
                == digest(root / "analysis" / filename)
                == audit[field],
                "audit copy differs",
            )
        require(
            digest(root / "run/experiment.json")
            == digest(root / "analysis/experiment.json"),
            "experiment snapshot differs",
        )
        protocol = read(root / "run/protocol.json")
        for field in (
            "case_ids",
            "document_ids",
            "provider",
            "order",
            "service_policy",
        ):
            require(protocol[field] == plan[field], "protocol differs from plan")
        require(
            protocol["config"] == plan["config_per_arm"], "budget differs from plan"
        )
        require(audit["accounting"] == record["accounting"], "accounting differs")
        db = sqlite3.connect(
            (root / "run/journal.sqlite3").resolve().as_uri() + "?mode=ro", uri=True
        )
        errors, event_errors = Counter(), Counter()
        done, sent = 0, 0
        timing = {a: 0.0 for a in plan["order"]}
        statuses = {a: Counter() for a in plan["order"]}
        deliveries = {a: Counter() for a in plan["order"] if a.startswith("reliable_")}
        try:
            for arm, state, raw, sha in db.execute(
                "SELECT arm,state,receipt,receipt_hash FROM requests"
            ):
                sent += state == "sent"
                if state != "done":
                    continue
                done += 1
                payload = json.loads(raw)
                require(fingerprint(payload) == sha, "receipt hash differs")
                timing[arm] += payload["duration_ms"]
                if payload["kind"] == "error":
                    errors[payload["code"]] += 1
            for arm, raw, sha in db.execute("SELECT arm,event,event_hash FROM cases"):
                event = json.loads(raw)
                require(fingerprint(event) == sha, "case hash differs")
                statuses[arm][event["decision"]["status"]] += 1
                if arm in deliveries:
                    deliveries[arm][event["delivery"]["status"]] += 1
                event_errors.update(
                    a["error_code"] for a in event["attempts"] if a["error_code"]
                )
        finally:
            db.close()
        require(
            done == audit["accounting"]["recorded_requests"]
            and sent == audit["accounting"]["unknown_inflight"],
            "request states differ",
        )
        for arm in plan["order"]:
            require(
                sum(statuses[arm].values()) == audit["results"][arm]["persisted_cases"],
                "case coverage differs",
            )
        return {
            "schema_version": "controller-pilot-report/v1",
            "status": audit["status"],
            "reason": record["reason"],
            "plan_sha256": digest(root / "plan.json"),
            "audit_sha256": digest(root / "analysis/summary.json"),
            "reporter_sha256": digest(Path(__file__)),
            "cases": len(plan["case_ids"]),
            "case_ids": plan["case_ids"],
            "order": plan["order"],
            "provider": plan["provider"],
            "paired_comparison_complete": audit["paired_comparison_complete"],
            "results": audit["results"],
            "persisted_status_counts": {a: dict(c) for a, c in statuses.items()},
            "persisted_delivery_status_counts": {
                a: dict(c) for a, c in deliveries.items()
            },
            "policy_comparisons": audit["policy_comparisons"],
            "role_comparisons": audit["role_comparisons"],
            "paired_revision_metrics": audit["paired_revision_metrics"],
            "accounting": audit["accounting"],
            "provider_error_counts": dict(sorted(errors.items())),
            "trace_error_counts": dict(sorted(event_errors.items())),
            "recorded_provider_duration_ms_by_arm": timing,
            "cost_amount": None,
            "requests_linked_to_terminal_traces": audit[
                "requests_linked_to_terminal_traces"
            ],
            "receipt_only_requests_without_terminal_trace": audit[
                "receipt_only_requests_without_terminal_trace"
            ],
            "limitations": [
                plan["limitations"],
                "No original gold-file reads or model calls during export. Missing quality metrics stay null. Provider duration excludes pacing, tools and unknown inflight; not end-to-end latency. No trusted price schedule, so cost amount is null.",
            ],
        }


def markdown(report):
    lines = [
        "# 控制器五组开发对照",
        "",
        f"状态：{report['status']}；停止原因：{report['reason'] or '无'}。冻结案例：{report['cases']}；完整配对：{report['paired_comparison_complete']}。",
        "",
        "| 分支 | 已保存案例 | 严格完成 | 标签正确 | 联合精确正确 | 已记录请求 | usage未知 |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for arm in report["order"]:
        item = report["results"][arm]
        metric = item["metrics"]
        completed = str(metric["completed"]) if metric else "未评分"
        correct = (
            str(round(metric["accuracy"] * report["cases"])) if metric else "未评分"
        )
        joint = (
            str(round(metric["joint_exact_accuracy"] * report["cases"]))
            if metric
            else "未评分"
        )
        lines.append(
            f"| {arm} | {item['persisted_cases']} | {completed} | {correct} | {joint} | {item['usage']['recorded_requests']} | {item['usage']['unknown_usage_requests']} |"
        )
    lines.extend(
        [
            "",
            "失败保留在固定分母；未完成分支不评分。暂定交付数量在JSON单独记录，不作为严格纠错；未完成分支的交付质量仍为空。",
            "",
            f"接口错误：`{json.dumps(report['provider_error_counts'], ensure_ascii=False)}`。",
            "",
            *[str(value) for value in report["limitations"]],
        ]
    )
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--experiment", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    report = collect(args.experiment)
    require(not args.output.exists(), "choose a fresh report directory")
    args.output.mkdir(parents=True)
    atomic_json(args.output / "report.json", report)
    (args.output / "report.md").write_text(markdown(report), encoding="utf-8")
    shutil.copy2(Path(__file__), args.output / "reporter.py")
    print(
        json.dumps(
            {
                "status": report["status"],
                "cases": report["cases"],
                "accounting": report["accounting"],
            },
            indent=2,
        )
    )
