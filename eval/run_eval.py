"""Enterprise offline evaluation CLI."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Callable

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8")

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from eval.suite import (  # noqa: E402
    EvalCase,
    SuiteExecutionError,
    SuiteValidationError,
    evaluate_suites,
    extend_suite,
    load_suite,
    quiet_evaluation_logs,
)


_ROOT = Path(__file__).resolve().parent.parent
_DEFAULT_SUITE = (
    Path(__file__).resolve().parent / "suites" / "enterprise_v1" / "manifest.json"
)
_LEGACY_SUITE = Path(__file__).resolve().parent / "eval_set.json"


def main(
    argv: list[str] | None = None,
    *,
    hit_resolver: Callable[[EvalCase], Any] | None = None,
) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        with quiet_evaluation_logs(enabled=not args.verbose):
            public_path = Path(args.suite).resolve()
            public_suite = load_suite(public_path)
            if public_suite.legacy and public_path == _LEGACY_SUITE.resolve():
                public_suite = extend_suite(public_suite, _synthetic_eval_cases())
            suites = [public_suite]
            suites.extend(load_suite(path, private=True) for path in args.private_suite)
            report = evaluate_suites(
                suites,
                hit_resolver=hit_resolver,
                mode=args.mode,
            )
        if args.output == "-":
            print(json.dumps(report, ensure_ascii=False, indent=2))
        else:
            _print_human_report(report)
            if args.output:
                output_path = Path(args.output)
                output_path.parent.mkdir(parents=True, exist_ok=True)
                output_path.write_text(
                    json.dumps(report, ensure_ascii=False, indent=2),
                    encoding="utf-8",
                )
        return 1 if args.fail_on_gate and not report["gate"]["passed"] else 0
    except (SuiteValidationError, SuiteExecutionError) as exc:
        print(f"offline evaluation error: {exc}", file=sys.stderr)
        return 2


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="合同审查 Agent 企业离线评估")
    parser.add_argument(
        "--suite",
        default=str(_DEFAULT_SUITE),
        help="公开评估 suite/manifest JSON 路径",
    )
    parser.add_argument(
        "--private-suite",
        action="append",
        default=[],
        help="私有评估 suite JSON 路径；可重复指定",
    )
    parser.add_argument(
        "--mode",
        choices=("development", "release", "production"),
        default="development",
        help="release/production 模式强制要求至少一个可用的私有标注 holdout",
    )
    parser.add_argument(
        "--output",
        help="JSON report 输出路径；使用 - 输出到 stdout",
    )
    parser.add_argument(
        "--fail-on-gate",
        action="store_true",
        help="质量门禁失败时返回退出码 1",
    )
    parser.add_argument(
        "--verbose",
        action="store_true",
        help="保留 parser/rule-engine 的逐用例 INFO 日志",
    )
    return parser


def _print_human_report(report: dict[str, Any]) -> None:
    metrics = report["metrics"]
    smoke = report["smoke"]
    print("=" * 76)
    print("合同审查 Agent —— 企业离线评估")
    print("=" * 76)
    for case in report["cases"]:
        status = "PASS" if case["passed"] else "FAIL"
        print(
            f"[{status}] {case['suite_id']}/{case['case_id']} "
            f"recall={case['recall']:.1%} precision={case['precision']:.1%} "
            f"policy={case['label_policy']}"
        )
        if case["missed"]:
            print(f"  missed: {', '.join(case['missed'])}")
        if case["violations"]:
            print(f"  must-not violations: {', '.join(case['violations'])}")
        if case["unexpected"]:
            disposition = "review queue" if case["label_policy"] == "partial" else "false positive"
            print(f"  unexpected ({disposition}): {', '.join(case['unexpected'])}")
    print("-" * 76)
    print(
        f"cases={metrics['cases']} passed={metrics['passed_cases']} "
        f"failed={metrics['failed_cases']} micro_recall={metrics['micro_recall']:.1%} "
        f"micro_precision={metrics['micro_precision']:.1%} "
        f"macro_recall={metrics['macro_recall']:.1%} "
        f"macro_precision={metrics['macro_precision']:.1%}"
    )
    print(
        f"must_not_violations={metrics['must_not_violations']} "
        f"complete_unexpected={metrics['complete_unexpected']} "
        f"review_queue={metrics['review_queue']} "
        f"gate={'PASS' if report['gate']['passed'] else 'FAIL'}"
    )
    print(
        f"verified_complete_precision={metrics['verified_complete_precision']:.1%} "
        f"complete_cases={metrics['verified_complete_cases']} "
        f"partial_unexpected_rate={metrics['partial_unexpected_rate']:.1%} "
        f"partial_cases={metrics['partial_cases']}"
    )
    if smoke["cases"]:
        print(
            f"smoke={smoke['cases']} passed={smoke['passed_cases']} "
            f"failed={smoke['failed_cases']} success={smoke['success_rate']:.1%} "
            f"p95={smoke['duration_ms']['p95']:.1f}ms"
        )
    _print_rule_slices(report)
    for failure in report["gate"]["failures"]:
        print(
            f"  gate failure {failure['suite_id']}:{failure['gate']} "
            f"actual={failure['actual']} {failure['operator']} {failure['threshold']}"
        )
    print("=" * 76)


def _print_rule_slices(report: dict[str, Any]) -> None:
    """Per-rule 异常与零正例覆盖:让单条规则的回归和无保护规则一眼可见。"""
    rule_slices = report.get("rule_slices") or {}
    problem_rules = {
        rule_id: item
        for rule_id, item in rule_slices.items()
        if item["false_negatives"] or item["must_not_violations"] or item["complete_unexpected"]
    }
    if problem_rules:
        print("-" * 76)
        print("per-rule 异常切片(漏报/违规命中/误报):")
        for rule_id, item in sorted(problem_rules.items()):
            print(
                f"  {rule_id}: tp={item['true_positives']} fn={item['false_negatives']} "
                f"violations={item['must_not_violations']} "
                f"unexpected={item['complete_unexpected']} recall={item['recall']:.0%}"
            )
    coverage = report.get("rule_coverage") or {}
    zero_rules = coverage.get("zero_positive_rules") or []
    if zero_rules:
        total = coverage.get("rules_total")
        unprotected = set(coverage.get("unprotected_rules") or [])
        print("-" * 76)
        print(
            f"零正例规则 {len(zero_rules)}/{total if total is not None else '?'}"
            "(评估集没有正例;带 * 者连规则内嵌 examples 微用例也没有,完全无保护):"
        )
        for rule_id in zero_rules:
            marker = " *" if rule_id in unprotected else ""
            print(f"  {rule_id}{marker}")


def _synthetic_eval_cases() -> list[dict[str, Any]]:
    """Compatibility wrapper for the existing deterministic 45-case corpus."""
    from app.evaluation import synthetic_eval_cases

    return synthetic_eval_cases()


if __name__ == "__main__":
    raise SystemExit(main())
