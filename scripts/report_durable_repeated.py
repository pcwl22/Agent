"""Export completed durable batch audits; no provider calls or gold-file access."""

from __future__ import annotations

import argparse
import json
import math
import shutil
import sqlite3
from collections import Counter
from pathlib import Path
from statistics import median

from app.verification.baseline import digest
from app.verification.durable_runner import atomic_json
from app.verification.request_journal import fingerprint, writer_lock


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def require(condition, message):
    if not condition:
        raise ValueError(message)


def timings(rows, started):
    durations = []
    ends = []
    for row in rows:
        if row["state"] != "done":
            continue
        receipt = json.loads(row["receipt"])
        require(fingerprint(receipt) == row["receipt_hash"], "receipt hash differs")
        duration = receipt["duration_ms"] / 1000
        require(math.isfinite(duration) and duration >= 0, "invalid request duration")
        durations.append(duration)
        ends.append(row["sent_at"] + duration)
    ordered = sorted(durations)
    return {
        "request_latency_samples": len(ordered),
        "request_seconds_sum": sum(ordered),
        "request_seconds_median": median(ordered) if ordered else None,
        "request_seconds_p95_nearest_rank": ordered[math.ceil(0.95 * len(ordered)) - 1]
        if ordered
        else None,
        "observed_arm_wall_seconds": max(0, max(ends) - started) if ends else None,
        "note": "Client receipt latency includes failed attempts; observed wall runs from arm start to last received reply, including gates/retries/downtime, excluding final local processing. Not provider billing time.",
    }


def collect(root):
    """Use the independent audit plus immutable receipt copies, without rescoring."""
    with writer_lock(root / "batch.lock"):
        batch, plan = read(root / "batch.json"), read(root / "plan.json")
        require(batch["status"] in {"finished", "stopped"}, "collection has not ended")
        require(batch["active_repeat"] is None, "batch has an active repeat")
        analysis = root / "analysis"
        require(
            (analysis / "summary.json").exists(), "independent audit is not complete"
        )
        audit = read(analysis / "summary.json")
        require(
            audit["schema_version"] == "durable-repeated-audit/v1", "unsupported audit"
        )
        require(
            digest(root / "plan.json") == batch["plan_sha256"] == audit["plan_sha256"],
            "plan hash differs",
        )
        for name in ("plan.json", "batch.json"):
            require(
                digest(root / name) == digest(analysis / name),
                "batch audit copy differs",
            )
        for name, sha in plan["sources"].items():
            require(digest(root / "code" / name) == sha, "frozen source copy differs")
        require(audit["status"] == batch["status"], "audit status differs")
        require(
            [r["repeat"] for r in audit["results"]]
            == [r["repeat"] for r in batch["runs"]],
            "audit repeat order differs",
        )
        names = [r["repeat"] for r in batch["runs"]]
        require(names == plan["order"][: len(names)], "batch order differs")
        require(
            batch["unrun_repeats"]
            == audit["unrun_repeats"]
            == plan["order"][len(names) :],
            "unrun repeats differ",
        )
        require(audit["planned_repeats"] == len(plan["order"]), "planned count differs")
        if batch["status"] == "finished":
            require(
                names == plan["order"]
                and all(r["status"] == "finished" for r in batch["runs"]),
                "finished batch is incomplete",
            )
        else:
            require(
                bool(names)
                and batch["runs"][-1]["status"] == "stopped"
                and all(r["status"] == "finished" for r in batch["runs"][:-1]),
                "batch continued after stop",
            )
        rows = []
        for item, rep in zip(batch["runs"], audit["results"], strict=True):
            name = item["repeat"]
            source, copy = root / name, analysis / name
            require(
                {k: v for k, v in rep.items() if k != "repeat"}
                == read(copy / "summary.json"),
                "repeat audit differs",
            )
            require(
                digest(source / "experiment.json") == item["experiment_sha256"],
                "repeat experiment differs",
            )
            require(rep["status"] == item["status"], "repeat status differs")
            for filename, sha in (
                ("journal.sqlite3", rep["journal_sha256"]),
                ("protocol.json", rep["protocol_sha256"]),
            ):
                require(
                    digest(source / filename) == digest(copy / filename) == sha,
                    "audit snapshot differs",
                )
            require(
                digest(source / "experiment.json") == digest(copy / "experiment.json"),
                "experiment audit copy differs",
            )
            protocol = read(copy / "protocol.json")
            for key in ("case_ids", "document_ids", "provider", "config", "profiles"):
                require(protocol[key] == plan[key], "repeat protocol differs from plan")
            db = sqlite3.connect(
                (copy / "journal.sqlite3").resolve().as_uri() + "?mode=ro", uri=True
            )
            db.row_factory = sqlite3.Row
            try:
                requests = list(db.execute("SELECT * FROM requests"))
                events = {arm: [] for arm in ("initial", "self", "reviewer")}
                for row in db.execute("SELECT arm,event FROM cases"):
                    events[row["arm"]].append(json.loads(row["event"]))
                starts = {
                    r["name"]: r["started"] for r in db.execute("SELECT * FROM arms")
                }
            finally:
                db.close()
            arms = {}
            for arm in ("initial", "self", "reviewer"):
                ar = rep["results"][arm]
                saved = events[arm]
                require(len(saved) == ar["persisted_cases"], "case count differs")
                metrics = ar["metrics"]
                require(
                    (metrics is not None) == (arm in rep["scored_arms"]),
                    "scoring coverage differs",
                )
                if metrics:
                    require(
                        metrics["cases"] == len(plan["case_ids"]) == len(saved),
                        "quality denominator differs",
                    )
                req = [r for r in requests if r["arm"] == arm]
                require(
                    sum(r["state"] in {"sent", "done"} for r in req)
                    == ar["usage"]["recorded_requests"],
                    "request count differs",
                )
                errors = Counter(
                    json.loads(r["receipt"])["code"]
                    for r in req
                    if r["state"] == "done"
                    and json.loads(r["receipt"])["kind"] == "error"
                )
                arms[arm] = {
                    "persisted_cases": len(saved),
                    "unrun_case_ids": ar["unrun_case_ids"],
                    "status_counts": dict(
                        Counter(e["decision"]["status"] for e in saved)
                    ),
                    "label_correct": sum(c["tp"] for c in metrics["by_class"].values())
                    if metrics
                    else None,
                    "joint_correct": round(
                        metrics["joint_exact_accuracy"] * metrics["cases"]
                    )
                    if metrics
                    else None,
                    "metrics": metrics,
                    "usage": ar["usage"],
                    "provider_errors": dict(errors),
                    "failures": [
                        {"case_id": e["case_id"], "reason": e["decision"]["reason"]}
                        for e in saved
                        if e["decision"]["status"] == "failed"
                    ],
                    "timing": timings(req, starts.get(arm, 0)),
                    "paired_revision": rep["paired_revision_metrics"].get(arm),
                }
            rows.append(
                {
                    "repeat": name,
                    "status": item["status"],
                    "stop_reason": item["reason"],
                    "paired_complete": rep["paired_comparison_complete"],
                    "arms": arms,
                }
            )
        complete = [r["repeat"] for r in rows if r["paired_complete"]]
        require(
            complete == audit["complete_paired_repeats"],
            "complete paired count differs",
        )
        keys = tuple(audit["accounting"])
        require(
            {k: sum(rep["accounting"][k] for rep in audit["results"]) for k in keys}
            == audit["accounting"],
            "total accounting differs",
        )
        return {
            "schema_version": "durable-repeated-report/v1",
            "status": batch["status"],
            "plan_sha256": batch["plan_sha256"],
            "audit_sha256": digest(analysis / "summary.json"),
            "reporter_sha256": digest(Path(__file__)),
            "unique_cases": len(plan["case_ids"]),
            "document_ids": plan["document_ids"],
            "planned_repeats": len(plan["order"]),
            "complete_paired_repeats": complete,
            "unrun_repeats": batch["unrun_repeats"],
            "results": rows,
            "accounting": audit["accounting"],
            "cost": None,
            "limitations": [
                plan["limitations"],
                audit["aggregation_note"],
                "Receipt latencies are client observations; unknown token usage and monetary cost are not zero. Hash checks detect inconsistent artifacts, not coordinated rewriting.",
            ],
        }


def markdown(report):
    lines = [
        "# 完整开发合同配对重复评测结果",
        "",
        f"采集状态：`{report['status']}`。不同案例{report['unique_cases']}例，计划{report['planned_repeats']}轮，完整配对{len(report['complete_paired_repeats'])}轮。",
        "",
        "| 轮次 | 分支 | 已存终态 | 成功判断 | 标签正确 | 联合精确正确 | 新请求 | usage未知 | 请求延迟中位数/秒 |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for rep in report["results"]:
        for name, arm in rep["arms"].items():
            m = arm["metrics"]
            correct = f"{arm['label_correct']}/{m['cases']}" if m else "未评分"
            joint = f"{arm['joint_correct']}/{m['cases']}" if m else "未评分"
            latency = arm["timing"]["request_seconds_median"]
            latency = f"{latency:.2f}" if latency is not None else "未知"
            lines.append(
                f"| {rep['repeat']} | {name} | {arm['persisted_cases']} | {arm['status_counts'].get('completed', 0)} | {correct} | {joint} | {arm['usage']['recorded_requests']} | {arm['usage']['unknown_usage_requests']} | {latency} |"
            )
    lines += ["", f"未运行重复：{', '.join(report['unrun_repeats']) or '无'}。", ""]
    for rep in report["results"]:
        if rep["stop_reason"]:
            lines += [f"{rep['repeat']}停止原因：`{rep['stop_reason']}`。", ""]
        for name in ("self", "reviewer"):
            rev = rep["arms"][name]["paired_revision"]
            if rev:
                c = rev["counts"]
                lost = c["regressed_to_wrong_label"] + c["regressed_to_no_decision"]
                lines += [
                    f"{rep['repeat']} / {name}：纠正已有错误标签{c['corrected_wrong_label']}例，恢复未判断{c['recovered_no_decision']}例，丢失原正确答案{lost}例；联合精确结果增加{c['joint_gained']}例、丢失{c['joint_lost']}例。",
                    "",
                ]
    a = report["accounting"]
    lines += [
        f"请求{a['recorded_requests']}次，usage已知{a['known_usage_requests']}次、未知{a['unknown_usage_requests']}次；已知输入{a['known_prompt_tokens']}、输出{a['known_completion_tokens']} token。金额未知。",
        "",
        "结果按轮次报告；重复案例不增加独立样本数。不完整分支未评分，失败保留在完整分支分母。请求延迟包含错误尝试；详细组时间、失败案例和修订计数见report.json。",
        "",
    ]
    return "\n".join(lines)


def export(root, output):
    report = collect(root)
    output.mkdir(parents=True, exist_ok=False)
    atomic_json(output / "report.json", report)
    (output / "report.md").write_text(markdown(report), encoding="utf-8")
    shutil.copy2(__file__, output / "reporter.py")
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--batch", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    report = export(args.batch, args.output)
    print(
        json.dumps(
            {
                k: report[k]
                for k in (
                    "status",
                    "complete_paired_repeats",
                    "unrun_repeats",
                    "accounting",
                )
            },
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    main()
