"""TDD contracts for versioned offline-evaluation baselines and CI gates."""
from __future__ import annotations

import json


def _report(*, recall=1.0, violations=0, unexpected=0, coverage="complete"):
    return {
        "schema_version": "1",
        "label_coverage": coverage,
        "metrics": {
            "cases": 50,
            "average_recall": recall,
            "missed": 0,
            "violations": violations,
            "unexpected": unexpected,
        },
        "sources": {"public_cases": 50, "private_holdout_cases": 0},
        "case_results": [{"file": "development-only.txt", "matched": ["R-PUBLIC"]}],
    }


def test_save_versioned_baseline_keeps_metrics_but_strips_case_details(tmp_path):
    from eval.baseline import save_baseline

    path = save_baseline(_report(), tmp_path, version="rules-2026.07.10")
    saved = json.loads(path.read_text(encoding="utf-8"))

    assert path.name == "baseline-rules-2026.07.10.json"
    assert saved["baseline_version"] == "rules-2026.07.10"
    assert saved["metrics"]["average_recall"] == 1.0
    assert "case_results" not in saved
    assert len(saved["metrics_sha256"]) == 64


def test_complete_labels_gate_recall_violations_and_unexpected_regressions():
    from eval.baseline import compare_metrics

    baseline = _report(recall=1.0, violations=0, unexpected=1)
    candidate = _report(recall=0.98, violations=1, unexpected=2)

    diff = compare_metrics(baseline, candidate)

    assert diff["passed"] is False
    failed = {gate["name"] for gate in diff["gates"] if not gate["passed"]}
    assert failed == {"average_recall", "violations", "unexpected"}
    assert all(gate["hard"] for gate in diff["gates"])


def test_partial_labels_queue_unexpected_for_review_without_hard_failure():
    from eval.baseline import compare_metrics

    baseline = _report(unexpected=1)
    candidate = _report(unexpected=7, coverage="partial")

    diff = compare_metrics(baseline, candidate)

    assert diff["passed"] is True
    unexpected_gate = next(g for g in diff["gates"] if g["name"] == "unexpected")
    assert unexpected_gate["hard"] is False
    assert unexpected_gate["passed"] is True
    assert diff["review_queue"] == {
        "unexpected_count": 7,
        "unexpected_delta": 7,
        "requires_review": True,
        "hard_failure": False,
    }


def test_private_holdout_contributes_metrics_without_leaking_labels(
    tmp_path,
):
    from eval import baseline

    public_path = tmp_path / "public.json"
    private_path = tmp_path / "private.json"
    public_path.write_text(
        json.dumps(
            {
                "cases": [
                    {
                        "file": "public.txt",
                        "text": "甲乙双方签订服务合同。",
                        "expected_rule_ids": [],
                        "must_not_hit": [],
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    private_path.write_text(
        json.dumps(
            {
                "cases": [
                    {
                        "file": "secret-customer-contract.txt",
                        "text": "private text",
                        "expected_rule_ids": ["R-SECRET-LABEL"],
                        "must_not_hit": ["R-PRIVATE-FORBIDDEN"],
                    }
                ]
            }
        ),
        encoding="utf-8",
    )

    report = baseline.evaluate_suite(
        eval_set_path=public_path,
        private_holdout_path=private_path,
        include_synthetic=False,
        label_coverage="complete",
        mode="production",
    )

    serialized = json.dumps(report, ensure_ascii=False)
    assert report["metrics"]["cases"] == 2
    assert report["mode"] == "production"
    assert report["metrics"]["missed"] >= 1
    assert report["private_holdout"] == {
        "enabled": True,
        "cases": 1,
        "labels_redacted": True,
    }
    assert [item["file"] for item in report["case_results"]] == ["public.txt"]
    assert "secret-customer-contract" not in serialized
    assert "R-SECRET-LABEL" not in serialized
    assert "R-PRIVATE-FORBIDDEN" not in serialized


def test_private_holdout_path_can_come_from_environment(tmp_path):
    from eval.baseline import resolve_private_holdout_path

    holdout = tmp_path / "holdout.json"
    assert resolve_private_holdout_path(
        None,
        environ={"PRIVATE_HOLDOUT_PATH": str(holdout)},
    ) == holdout


def test_release_evaluation_fails_closed_without_private_holdout(tmp_path):
    import pytest

    from eval.baseline import BaselineError, evaluate_suite

    public_path = tmp_path / "public.json"
    public_path.write_text(json.dumps({"cases": []}), encoding="utf-8")

    with pytest.raises(
        BaselineError,
        match="release mode requires at least one private holdout",
    ):
        evaluate_suite(
            eval_set_path=public_path,
            include_synthetic=False,
            mode="release",
        )


def test_baseline_cli_exposes_explicit_evaluation_mode():
    from eval.baseline import build_parser

    args = build_parser().parse_args(["gate", "--baseline", "baseline.json"])
    assert args.mode == "development"

    args = build_parser().parse_args(
        ["gate", "--baseline", "baseline.json", "--mode", "production"]
    )
    assert args.mode == "production"


def test_compare_cli_writes_machine_readable_diff_and_failure_exit_code(tmp_path):
    from eval.baseline import main

    baseline_path = tmp_path / "baseline.json"
    candidate_path = tmp_path / "candidate.json"
    diff_path = tmp_path / "diff.json"
    baseline_path.write_text(json.dumps(_report()), encoding="utf-8")
    candidate_path.write_text(json.dumps(_report(recall=0.9)), encoding="utf-8")

    exit_code = main(
        [
            "compare",
            "--baseline",
            str(baseline_path),
            "--candidate",
            str(candidate_path),
            "--output",
            str(diff_path),
        ]
    )

    diff = json.loads(diff_path.read_text(encoding="utf-8"))
    assert exit_code == 1
    assert diff["passed"] is False
    assert next(g for g in diff["gates"] if g["name"] == "average_recall")[
        "passed"
    ] is False


def test_baseline_cli_defaults_to_enterprise_manifest():
    from eval.baseline import build_parser

    args = build_parser().parse_args(["evaluate"])
    assert args.eval_set.replace("\\", "/").endswith(
        "eval/suites/enterprise_v1/manifest.json"
    )


def test_baseline_pins_dataset_identity_and_rejects_dataset_drift(tmp_path):
    from eval.baseline import compare_metrics, save_baseline

    candidate = _report()
    candidate["suites"] = [
        {
            "suite_id": "enterprise_v1",
            "version": "1.0.0",
            "dataset_sha256": "a" * 64,
        }
    ]
    candidate["ruleset_identity"] = {"rules_sha256": "b" * 64}
    baseline_path = save_baseline(candidate, tmp_path, version="rules-a")
    baseline = json.loads(baseline_path.read_text(encoding="utf-8"))

    assert baseline["evaluation_identity"]["datasets"] == candidate["suites"]
    assert baseline["evaluation_identity"]["ruleset"] == candidate["ruleset_identity"]

    drifted = json.loads(json.dumps(candidate))
    drifted["suites"][0]["dataset_sha256"] = "c" * 64
    diff = compare_metrics(baseline, drifted)
    dataset_gate = next(g for g in diff["gates"] if g["name"] == "dataset_identity")
    assert dataset_gate["hard"] is True
    assert dataset_gate["passed"] is False
    assert diff["passed"] is False
