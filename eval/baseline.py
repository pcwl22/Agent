"""Versioned offline-evaluation baselines and machine-readable CI gates.

This module intentionally wraps the existing deterministic runner instead of
changing it. Private holdout labels contribute only aggregate metrics and are
never emitted in development-facing case details.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import tempfile
from collections.abc import Mapping, Sequence
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

_ROOT = Path(__file__).resolve().parent.parent
_DEFAULT_EVAL_SET = (
    Path(__file__).resolve().parent / "suites" / "enterprise_v1" / "manifest.json"
)
_LEGACY_EVAL_SET = Path(__file__).resolve().parent / "eval_set.json"
_SCHEMA_VERSION = "1"


class BaselineError(RuntimeError):
    pass


def evaluate_suite(
    *,
    eval_set_path: str | Path = _DEFAULT_EVAL_SET,
    private_holdout_path: str | Path | None = None,
    include_synthetic: bool = True,
    label_coverage: str | None = None,
    verbose: bool = False,
    mode: str = "development",
) -> dict[str, Any]:
    if label_coverage not in {None, "complete", "partial"}:
        raise BaselineError("label_coverage must be complete or partial")
    from eval.run_eval import _synthetic_eval_cases
    from eval.suite import (
        SuiteValidationError,
        evaluate_suites,
        extend_suite,
        load_suite,
        quiet_evaluation_logs,
    )

    with quiet_evaluation_logs(enabled=not verbose):
        public_path = Path(eval_set_path)
        try:
            public_suite = load_suite(public_path)
            if (
                include_synthetic
                and public_suite.legacy
                and public_path.resolve() == _LEGACY_EVAL_SET.resolve()
            ):
                public_suite = extend_suite(public_suite, _synthetic_eval_cases())
            suites = [_override_label_policy(public_suite, label_coverage)]
        except Exception as exc:  # noqa: BLE001 - normalize suite errors for CLI
            raise BaselineError("unable to load public evaluation suite") from exc
        holdout_path = Path(private_holdout_path) if private_holdout_path else None
        if holdout_path is not None:
            try:
                private_suite = load_suite(holdout_path, private=True)
                suites.append(_override_label_policy(private_suite, label_coverage))
            except Exception as exc:  # noqa: BLE001
                raise BaselineError("unable to load private holdout suite") from exc
        try:
            raw_report = evaluate_suites(suites, mode=mode)
        except SuiteValidationError as exc:
            raise BaselineError(str(exc)) from exc
        except Exception as exc:  # noqa: BLE001
            raise BaselineError("offline evaluation suite execution failed") from exc

    private_case_keys = {
        (suite.suite_id, case.case_id)
        for suite in suites
        if suite.private
        for case in suite.cases
    }
    public_results = [
        result
        for result in raw_report["cases"]
        if (str(result["suite_id"]), str(result["case_id"])) not in private_case_keys
    ]
    public_review_queue = [
        item
        for item in raw_report["review_queue"]
        if (str(item["suite_id"]), str(item["case_id"])) not in private_case_keys
    ]
    private_count = len(private_case_keys)
    metrics = _normalize_suite_metrics(raw_report["metrics"])
    policies = {
        case.label_policy
        for suite in suites
        for case in suite.cases
        if case.label_policy != "unlabeled"
    }
    effective_coverage = label_coverage or (
        next(iter(policies)) if len(policies) == 1 else "mixed"
    )
    return {
        "schema_version": _SCHEMA_VERSION,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "mode": raw_report["mode"],
        "label_coverage": effective_coverage,
        "metrics": metrics,
        "sources": {
            "public_cases": len(public_results),
            "private_holdout_cases": private_count,
        },
        "case_results": public_results,
        "private_holdout": {
            "enabled": holdout_path is not None,
            "cases": private_count,
            "labels_redacted": True,
        },
        "review_queue": {
            "unexpected_count": metrics["review_queue"],
            "requires_review": metrics["review_queue"] > 0,
            "public_items": public_review_queue,
        },
        "smoke": raw_report["smoke"],
        "ruleset_identity": raw_report["ruleset_identity"],
        "environment": raw_report["environment"],
        "suites": raw_report["suites"],
    }


def save_baseline(
    evaluation_report: Mapping[str, Any],
    baseline_dir: str | Path,
    *,
    version: str,
) -> Path:
    normalized_version = version.strip()
    if not normalized_version:
        raise BaselineError("baseline version must be non-empty")
    safe_version = re.sub(r"[^A-Za-z0-9_.-]", "_", normalized_version).strip("._")
    if not safe_version:
        raise BaselineError("baseline version has no safe filename characters")
    metrics = _metrics(evaluation_report)
    sources = dict(evaluation_report.get("sources") or {})
    coverage = _coverage(evaluation_report)
    evaluation_identity = _evaluation_identity(evaluation_report)
    digest_payload = {
        "label_coverage": coverage,
        "metrics": metrics,
        "sources": sources,
        "evaluation_identity": evaluation_identity,
    }
    baseline = {
        "schema_version": _SCHEMA_VERSION,
        "baseline_version": normalized_version,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "label_coverage": coverage,
        "metrics": metrics,
        "sources": sources,
        "evaluation_identity": evaluation_identity,
        "metrics_sha256": _canonical_sha256(digest_payload),
    }
    destination = Path(baseline_dir) / f"baseline-{safe_version}.json"
    _write_json(destination, baseline)
    return destination


def compare_metrics(
    baseline: Mapping[str, Any],
    candidate: Mapping[str, Any],
) -> dict[str, Any]:
    baseline_metrics = _metrics(baseline)
    candidate_metrics = _metrics(candidate)
    candidate_coverage = _coverage(candidate)
    recall_baseline = _recall(baseline_metrics)
    recall_candidate = _recall(candidate_metrics)
    violations_baseline = _violations(baseline_metrics)
    violations_candidate = _violations(candidate_metrics)
    unexpected_baseline = _complete_unexpected(baseline_metrics, _coverage(baseline))
    unexpected_candidate = _complete_unexpected(candidate_metrics, candidate_coverage)
    review_queue_baseline = _review_queue_count(baseline_metrics, _coverage(baseline))
    review_queue_candidate = _review_queue_count(candidate_metrics, candidate_coverage)
    unexpected_hard = candidate_coverage != "partial"
    baseline_identity = _evaluation_identity(baseline)
    candidate_identity = _evaluation_identity(candidate)

    gates = [
        _gate(
            "average_recall",
            baseline=recall_baseline,
            candidate=recall_candidate,
            direction="not_decrease",
            passed=recall_candidate + 1e-12 >= recall_baseline,
            hard=True,
        ),
        _gate(
            "violations",
            baseline=violations_baseline,
            candidate=violations_candidate,
            direction="not_increase",
            passed=violations_candidate <= violations_baseline,
            hard=True,
        ),
        _gate(
            "unexpected",
            baseline=unexpected_baseline,
            candidate=unexpected_candidate,
            direction="not_increase",
            passed=(unexpected_candidate <= unexpected_baseline) if unexpected_hard else True,
            hard=unexpected_hard,
        ),
    ]
    if baseline_identity["datasets"] or candidate_identity["datasets"]:
        gates.append(
            {
                "name": "dataset_identity",
                "direction": "must_match",
                "baseline": baseline_identity["datasets"],
                "candidate": candidate_identity["datasets"],
                "passed": (
                    baseline_identity["datasets"] == candidate_identity["datasets"]
                ),
                "hard": True,
            }
        )
    review_queue = {
        "unexpected_count": review_queue_candidate,
        "unexpected_delta": review_queue_candidate - review_queue_baseline,
        "requires_review": review_queue_candidate > 0,
        "hard_failure": False,
    }
    return {
        "schema_version": _SCHEMA_VERSION,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "baseline_version": baseline.get("baseline_version"),
        "candidate_label_coverage": candidate_coverage,
        "passed": all(gate["passed"] for gate in gates if gate["hard"]),
        "baseline_metrics": baseline_metrics,
        "candidate_metrics": candidate_metrics,
        "baseline_evaluation_identity": baseline_identity,
        "candidate_evaluation_identity": candidate_identity,
        "gates": gates,
        "review_queue": review_queue,
    }


def resolve_private_holdout_path(
    cli_value: str | Path | None,
    *,
    environ: Mapping[str, str] | None = None,
) -> Path | None:
    if cli_value:
        return Path(cli_value)
    env = os.environ if environ is None else environ
    value = str(env.get("PRIVATE_HOLDOUT_PATH", "")).strip()
    return Path(value) if value else None


def _override_label_policy(suite: Any, policy: str | None) -> Any:
    if policy is None:
        return suite
    manifest = dict(suite.manifest)
    manifest["label_policy"] = policy
    return replace(
        suite,
        manifest=manifest,
        cases=tuple(
            case
            if case.label_policy == "unlabeled"
            else replace(case, label_policy=policy)
            for case in suite.cases
        ),
    )


def _normalize_suite_metrics(metrics: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "cases": int(metrics.get("cases", 0)),
        "average_recall": float(metrics.get("macro_recall", 0.0)),
        "micro_recall": float(metrics.get("micro_recall", 0.0)),
        "missed": int(metrics.get("missed", 0)),
        "violations": int(metrics.get("must_not_violations", 0)),
        "unexpected": int(metrics.get("complete_unexpected", 0)),
        "complete_unexpected": int(metrics.get("complete_unexpected", 0)),
        "review_queue": int(metrics.get("review_queue", 0)),
    }


def _metrics(document: Mapping[str, Any]) -> dict[str, Any]:
    metrics = document.get("metrics")
    if not isinstance(metrics, Mapping):
        raise BaselineError("metrics document must contain a metrics object")
    if "cases" not in metrics:
        raise BaselineError("metrics object is missing cases")
    if "average_recall" not in metrics and "micro_recall" not in metrics:
        raise BaselineError("metrics object is missing recall")
    if "violations" not in metrics and "must_not_violations" not in metrics:
        raise BaselineError("metrics object is missing violations")
    if not {"unexpected", "complete_unexpected", "review_queue"} & set(metrics):
        raise BaselineError("metrics object is missing required fields")
    return dict(metrics)


def _coverage(document: Mapping[str, Any]) -> str:
    value = str(document.get("label_coverage") or "complete")
    if value not in {"complete", "partial", "mixed"}:
        raise BaselineError("label_coverage must be complete, partial, or mixed")
    return value


def _evaluation_identity(document: Mapping[str, Any]) -> dict[str, Any]:
    stored = document.get("evaluation_identity")
    if isinstance(stored, Mapping):
        datasets = stored.get("datasets")
        ruleset = stored.get("ruleset")
        return {
            "datasets": list(datasets) if isinstance(datasets, list) else [],
            "ruleset": dict(ruleset) if isinstance(ruleset, Mapping) else {},
        }
    suites = document.get("suites")
    datasets: list[dict[str, Any]] = []
    if isinstance(suites, list):
        for suite in suites:
            if not isinstance(suite, Mapping):
                continue
            datasets.append(
                {
                    "suite_id": str(suite.get("suite_id") or ""),
                    "version": str(suite.get("version") or ""),
                    "dataset_sha256": str(suite.get("dataset_sha256") or ""),
                }
            )
    ruleset = document.get("ruleset_identity")
    return {
        "datasets": datasets,
        "ruleset": dict(ruleset) if isinstance(ruleset, Mapping) else {},
    }


def _recall(metrics: Mapping[str, Any]) -> float:
    return float(metrics.get("micro_recall", metrics.get("average_recall", 0.0)))


def _violations(metrics: Mapping[str, Any]) -> int:
    return int(metrics.get("violations", metrics.get("must_not_violations", 0)))


def _complete_unexpected(metrics: Mapping[str, Any], coverage: str) -> int:
    if "complete_unexpected" in metrics:
        return int(metrics["complete_unexpected"])
    if coverage == "partial":
        return 0
    return int(metrics.get("unexpected", 0))


def _review_queue_count(metrics: Mapping[str, Any], coverage: str) -> int:
    if "review_queue" in metrics:
        return int(metrics["review_queue"])
    if coverage == "partial":
        return int(metrics.get("unexpected", 0))
    return 0


def _gate(
    name: str,
    *,
    baseline: float | int,
    candidate: float | int,
    direction: str,
    passed: bool,
    hard: bool,
) -> dict[str, Any]:
    return {
        "name": name,
        "direction": direction,
        "baseline": baseline,
        "candidate": candidate,
        "delta": candidate - baseline,
        "passed": passed,
        "hard": hard,
    }


def _canonical_sha256(value: Any) -> str:
    encoded = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _write_json(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    serialized = json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    with tempfile.NamedTemporaryFile(
        "w",
        encoding="utf-8",
        dir=path.parent,
        delete=False,
        prefix=f".{path.name}.",
        suffix=".tmp",
    ) as handle:
        handle.write(serialized)
        temporary = Path(handle.name)
    temporary.replace(path)


def _read_json(path: str | Path) -> dict[str, Any]:
    try:
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise BaselineError("unable to read metrics JSON") from exc
    if not isinstance(payload, dict):
        raise BaselineError("metrics JSON root must be an object")
    return payload


def _emit(path: str, payload: Mapping[str, Any]) -> None:
    if path == "-":
        print(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        _write_json(Path(path), payload)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Offline evaluation baseline and CI gate")
    subparsers = parser.add_subparsers(dest="command", required=True)

    evaluate = subparsers.add_parser("evaluate", help="evaluate current rules")
    _add_evaluation_arguments(evaluate)
    evaluate.add_argument("--output", default="-", help="JSON output path or - for stdout")

    save = subparsers.add_parser("save", help="save a versioned metrics baseline")
    save.add_argument("--metrics", required=True, help="evaluation metrics JSON")
    save.add_argument("--baseline-dir", required=True)
    save.add_argument("--version", required=True)

    compare = subparsers.add_parser("compare", help="compare candidate metrics with baseline")
    compare.add_argument("--baseline", required=True)
    compare.add_argument("--candidate", required=True)
    compare.add_argument("--output", default="-")

    gate = subparsers.add_parser("gate", help="evaluate current rules and enforce CI gates")
    gate.add_argument("--baseline", required=True)
    gate.add_argument("--output", default="-")
    gate.add_argument("--candidate-output")
    _add_evaluation_arguments(gate)
    return parser


def _add_evaluation_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--eval-set", default=str(_DEFAULT_EVAL_SET))
    parser.add_argument("--private-holdout")
    parser.add_argument(
        "--mode",
        choices=("development", "release", "production"),
        default="development",
        help="release/production requires a loadable labeled private holdout",
    )
    parser.add_argument(
        "--label-coverage",
        choices=("complete", "partial"),
        default=None,
        help="override every suite label policy; default preserves suite manifests",
    )
    parser.add_argument("--no-synthetic", action="store_true")
    parser.add_argument("--verbose", action="store_true")


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.command == "evaluate":
            report = _evaluate_from_args(args)
            _emit(args.output, report)
            return 0
        if args.command == "save":
            path = save_baseline(
                _read_json(args.metrics),
                args.baseline_dir,
                version=args.version,
            )
            print(path)
            return 0
        if args.command == "compare":
            diff = compare_metrics(
                _read_json(args.baseline),
                _read_json(args.candidate),
            )
            _emit(args.output, diff)
            return 0 if diff["passed"] else 1
        if args.command == "gate":
            candidate = _evaluate_from_args(args)
            if args.candidate_output:
                _emit(args.candidate_output, candidate)
            diff = compare_metrics(_read_json(args.baseline), candidate)
            _emit(args.output, diff)
            return 0 if diff["passed"] else 1
    except BaselineError as exc:
        print(f"evaluation baseline error: {exc}", file=sys.stderr)
        return 2
    raise AssertionError("unreachable command")


def _evaluate_from_args(args: argparse.Namespace) -> dict[str, Any]:
    return evaluate_suite(
        eval_set_path=args.eval_set,
        private_holdout_path=resolve_private_holdout_path(args.private_holdout),
        include_synthetic=not args.no_synthetic,
        label_coverage=args.label_coverage,
        verbose=args.verbose,
        mode=args.mode,
    )


if __name__ == "__main__":
    raise SystemExit(main())
