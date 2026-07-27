from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from eval.run_eval import main
from eval.suite import (
    RuleEngineHitResolver,
    SuiteValidationError,
    dataset_sha256,
    evaluate_suites,
    load_suite,
)


ROOT = Path(__file__).resolve().parents[1]
ENTERPRISE_MANIFEST = ROOT / "eval" / "suites" / "enterprise_v1" / "manifest.json"


def _write_suite(
    path: Path,
    cases: list[dict],
    *,
    suite_id: str = "suite-test",
    label_policy: str = "complete",
    quality_gates: dict | None = None,
) -> Path:
    manifest = {
        "schema_version": "contract-agent-eval-suite/v1",
        "suite_id": suite_id,
        "version": "1.0.0",
        "label_policy": label_policy,
        "dataset_sha256": dataset_sha256(cases),
        "quality_gates": quality_gates or {},
    }
    path.write_text(
        json.dumps({"manifest": manifest, "cases": cases}, ensure_ascii=False),
        encoding="utf-8",
    )
    return path


def _mapping_resolver(mapping: dict[str, set[str]]):
    def resolve(case):
        return mapping[case.case_id]

    return resolve


def test_dataset_digest_is_stable_and_declared_digest_is_verified(tmp_path):
    left = [{"id": "c-1", "text": "合同", "expected_rule_ids": ["R-1"], "meta": {"b": 2, "a": 1}}]
    right = [{"meta": {"a": 1, "b": 2}, "expected_rule_ids": ["R-1"], "text": "合同", "id": "c-1"}]
    assert dataset_sha256(left) == dataset_sha256(right)

    path = _write_suite(tmp_path / "suite.json", left)
    loaded = load_suite(path)
    assert loaded.dataset_sha256 == dataset_sha256(left)
    assert loaded.manifest["version"] == "1.0.0"

    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["cases"][0]["text"] = "被篡改的合同"
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(SuiteValidationError, match="dataset_sha256"):
        load_suite(path)


def test_complete_and_partial_label_policies_have_distinct_precision_semantics(tmp_path):
    cases = [
        {
            "id": "complete-case",
            "text": "complete",
            "label_policy": "complete",
            "expected_rule_ids": ["R-EXPECTED"],
            "must_not_hit": [],
        },
        {
            "id": "partial-case",
            "text": "partial",
            "label_policy": "partial",
            "expected_rule_ids": ["R-EXPECTED"],
            "must_not_hit": [],
        },
    ]
    suite = load_suite(_write_suite(tmp_path / "labels.json", cases))
    report = evaluate_suites(
        [suite],
        hit_resolver=_mapping_resolver(
            {
                "complete-case": {"R-EXPECTED", "R-UNKNOWN"},
                "partial-case": {"R-EXPECTED", "R-UNKNOWN"},
            }
        ),
    )

    complete, partial = report["cases"]
    assert complete["precision"] == 0.5
    assert complete["passed"] is False
    assert complete["unexpected"] == ["R-UNKNOWN"]
    assert partial["precision"] == 1.0
    assert partial["passed"] is True
    assert partial["unexpected"] == ["R-UNKNOWN"]
    assert report["review_queue"] == [
        {
            "suite_id": "suite-test",
            "case_id": "partial-case",
            "rule_id": "R-UNKNOWN",
            "reason": "partial_label_unexpected_hit",
        }
    ]
    assert report["metrics"]["micro_precision"] == pytest.approx(2 / 3)
    assert report["metrics"]["macro_precision"] == 0.75
    assert report["metrics"]["verified_complete_precision"] == 0.5
    assert report["metrics"]["partial_unexpected_rate"] == 0.5


def test_report_contains_per_rule_slices_and_zero_positive_coverage(tmp_path):
    cases = [
        {
            "id": "case-1",
            "text": "one",
            "expected_rule_ids": ["R-HIT", "R-MISSED"],
            "must_not_hit": ["R-FORBIDDEN"],
        },
        {
            "id": "case-2",
            "text": "two",
            "label_policy": "partial",
            "expected_rule_ids": ["R-HIT"],
            "must_not_hit": [],
        },
    ]
    suite = load_suite(
        _write_suite(
            tmp_path / "rules.json",
            cases,
            quality_gates={"max_failed_cases": 2, "min_micro_recall": 0.0, "min_micro_precision": 0.0},
        )
    )

    class Resolver:
        def __call__(self, case):
            return {
                "case-1": {"R-HIT", "R-FORBIDDEN", "R-NOISY"},
                "case-2": {"R-HIT", "R-NOISY"},
            }[case.case_id]

        def rule_ids(self):
            return ["R-HIT", "R-MISSED", "R-FORBIDDEN", "R-NOISY", "R-NEVER-LABELED"]

    report = evaluate_suites([suite], hit_resolver=Resolver())

    slices = report["rule_slices"]
    assert slices["R-HIT"]["true_positives"] == 2
    assert slices["R-HIT"]["expected_cases"] == 2
    assert slices["R-HIT"]["recall"] == 1.0
    assert slices["R-MISSED"]["false_negatives"] == 1
    assert slices["R-MISSED"]["recall"] == 0.0
    assert slices["R-FORBIDDEN"]["must_not_violations"] == 1
    # complete 用例的 unexpected 记为误报,partial 用例的进入 review 队列
    assert slices["R-NOISY"]["complete_unexpected"] == 1
    assert slices["R-NOISY"]["review_queue"] == 1

    coverage = report["rule_coverage"]
    assert coverage["rules_total"] == 5
    assert coverage["rules_with_positive_labels"] == 2  # R-HIT / R-MISSED
    # 从未出现在任何 expected 里的规则被点名:它们的回归不受本评估集保护
    assert coverage["zero_positive_rules"] == ["R-FORBIDDEN", "R-NEVER-LABELED", "R-NOISY"]


def test_rule_coverage_degrades_gracefully_without_resolver_rule_ids(tmp_path):
    cases = [{"id": "case-1", "text": "one", "expected_rule_ids": ["R-HIT"], "must_not_hit": []}]
    suite = load_suite(_write_suite(tmp_path / "plain.json", cases))
    report = evaluate_suites(
        [suite],
        hit_resolver=_mapping_resolver({"case-1": {"R-HIT"}}),
    )
    assert report["rule_coverage"]["rules_total"] is None
    assert report["rule_coverage"]["zero_positive_rules"] == []
    assert report["rule_slices"]["R-HIT"]["true_positives"] == 1


def test_unprotected_rules_are_reported_but_do_not_block_development(tmp_path):
    suite = load_suite(
        _write_suite(
            tmp_path / "development.json",
            [{"id": "case-1", "text": "one", "expected_rule_ids": ["R-HIT"]}],
        )
    )

    class Resolver:
        def __call__(self, case):
            return {"R-HIT"}

        def rule_ids(self):
            return ["R-HIT", "R-UNPROTECTED"]

        def example_rule_ids(self):
            return ["R-HIT"]

    report = evaluate_suites([suite], hit_resolver=Resolver(), mode="development")

    assert report["rule_coverage"]["unprotected_rules"] == ["R-UNPROTECTED"]
    assert report["rule_coverage"]["release_gate_enforced"] is False
    assert report["gate"]["passed"] is True


@pytest.mark.parametrize("mode", ["release", "production"])
def test_unprotected_rules_block_release_modes(tmp_path, mode):
    public_suite = load_suite(
        _write_suite(
            tmp_path / "public.json",
            [{"id": "public-case", "text": "public", "expected_rule_ids": ["R-HIT"]}],
        )
    )
    private_suite = load_suite(
        _write_suite(
            tmp_path / "private.json",
            [{"id": "private-case", "text": "private", "expected_rule_ids": ["R-HIT"]}],
        ),
        private=True,
    )

    class Resolver:
        def __call__(self, case):
            return {"R-HIT"}

        def rule_ids(self):
            return ["R-HIT", "R-UNPROTECTED"]

        def example_rule_ids(self):
            return ["R-HIT"]

    report = evaluate_suites(
        [public_suite, private_suite],
        hit_resolver=Resolver(),
        mode=mode,
    )

    assert report["rule_coverage"]["release_gate_enforced"] is True
    assert report["gate"]["passed"] is False
    assert {
        "gate": "max_unprotected_rules",
        "operator": "<=",
        "threshold": 0,
        "actual": 1,
        "rule_ids": ["R-UNPROTECTED"],
    } in report["gate"]["failures"]


def test_must_not_violation_is_hard_failure_even_for_partial_labels(tmp_path):
    cases = [
        {
            "id": "partial-negative",
            "text": "negative",
            "label_policy": "partial",
            "expected_rule_ids": [],
            "must_not_hit": ["R-FORBIDDEN"],
        }
    ]
    suite = load_suite(_write_suite(tmp_path / "must-not.json", cases, label_policy="partial"))
    report = evaluate_suites(
        [suite],
        hit_resolver=_mapping_resolver({"partial-negative": {"R-FORBIDDEN", "R-UNKNOWN"}}),
    )

    case = report["cases"][0]
    assert case["violations"] == ["R-FORBIDDEN"]
    assert case["precision"] == 0.0
    assert case["passed"] is False
    assert report["metrics"]["must_not_violations"] == 1
    assert report["metrics"]["review_queue"] == 1


def test_report_contains_micro_macro_and_all_required_slices(tmp_path):
    cases = [
        {
            "id": "lease-a",
            "text": "A",
            "expected_rule_ids": ["R-1"],
            "must_not_hit": [],
            "contract_type": "lease",
            "perspective": "party_a",
            "risk": "high",
            "split": "regression",
        },
        {
            "id": "purchase-b",
            "text": "B",
            "expected_rule_ids": ["R-2"],
            "must_not_hit": [],
            "contract_type": "purchase",
            "perspective": "party_b",
            "risk_level": "low",
            "split": "holdout",
        },
    ]
    suite = load_suite(_write_suite(tmp_path / "slices.json", cases))
    report = evaluate_suites(
        [suite],
        hit_resolver=_mapping_resolver({"lease-a": {"R-1"}, "purchase-b": set()}),
    )

    assert report["metrics"]["micro_recall"] == 0.5
    assert report["metrics"]["macro_recall"] == 0.5
    assert report["slices"]["contract_type"]["lease"]["micro_recall"] == 1.0
    assert report["slices"]["contract_type"]["purchase"]["micro_recall"] == 0.0
    assert set(report["slices"]["perspective"]) == {"party_a", "party_b"}
    assert set(report["slices"]["risk"]) == {"high", "low"}
    assert set(report["slices"]["split"]) == {"regression", "holdout"}
    assert all("text" not in case for case in report["cases"])


def test_cli_combines_private_suite_writes_json_and_fails_only_on_gate(tmp_path):
    public_cases = [
        {
            "id": "public-case",
            "text": "public",
            "expected_rule_ids": ["R-PUBLIC"],
            "must_not_hit": [],
        }
    ]
    private_cases = [
        {
            "id": "private-case",
            "text": "secret contract text",
            "expected_rule_ids": ["R-PRIVATE"],
            "must_not_hit": [],
        }
    ]
    public_path = _write_suite(
        tmp_path / "public.json",
        public_cases,
        suite_id="public-suite",
        quality_gates={"min_micro_recall": 1.0, "max_failed_cases": 0},
    )
    private_path = _write_suite(
        tmp_path / "private.json",
        private_cases,
        suite_id="private-suite",
    )
    output = tmp_path / "report.json"
    resolver = _mapping_resolver({"public-case": set(), "private-case": {"R-PRIVATE"}})

    assert main(
        [
            "--suite",
            str(public_path),
            "--private-suite",
            str(private_path),
            "--mode",
            "release",
            "--output",
            str(output),
        ],
        hit_resolver=resolver,
    ) == 0
    report = json.loads(output.read_text(encoding="utf-8"))
    assert [
        item["suite_id"] for item in report["suites"] if not item["private"]
    ] == ["public-suite"]
    assert sum(1 for item in report["suites"] if item["private"]) == 1
    assert report["mode"] == "release"
    assert report["gate"]["passed"] is False
    serialized = output.read_text(encoding="utf-8")
    assert "secret contract text" not in serialized
    assert "private-suite" not in serialized

    assert main(
        [
            "--suite",
            str(public_path),
            "--private-suite",
            str(private_path),
            "--mode",
            "release",
            "--fail-on-gate",
        ],
        hit_resolver=resolver,
    ) == 1


@pytest.mark.parametrize("mode", ["release", "production"])
def test_release_modes_fail_closed_without_private_holdout(tmp_path, capsys, mode):
    public_path = _write_suite(
        tmp_path / "public.json",
        [
            {
                "id": "public-case",
                "text": "public",
                "expected_rule_ids": [],
                "must_not_hit": [],
            }
        ],
    )

    assert main(["--suite", str(public_path), "--mode", mode]) == 2
    assert "requires at least one private holdout" in capsys.readouterr().err


def test_release_mode_fails_closed_when_private_holdout_cannot_be_loaded(
    tmp_path,
    capsys,
):
    public_path = _write_suite(
        tmp_path / "public.json",
        [
            {
                "id": "public-case",
                "text": "public",
                "expected_rule_ids": [],
                "must_not_hit": [],
            }
        ],
    )

    assert main(
        [
            "--suite",
            str(public_path),
            "--private-suite",
            str(tmp_path / "missing-private.json"),
            "--mode",
            "release",
        ]
    ) == 2
    assert "cannot read suite" in capsys.readouterr().err


def test_module_entrypoint_propagates_release_configuration_exit_code():
    result = subprocess.run(
        [sys.executable, "-m", "eval.run_eval", "--mode", "production"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )

    assert result.returncode == 2
    assert "requires at least one private holdout" in result.stderr


def test_release_mode_rejects_private_holdout_without_complete_labels(
    tmp_path,
    capsys,
):
    public_path = _write_suite(
        tmp_path / "public.json",
        [
            {
                "id": "public-case",
                "text": "public",
                "expected_rule_ids": [],
                "must_not_hit": [],
            }
        ],
    )
    private_path = _write_suite(
        tmp_path / "private.json",
        [
            {
                "id": "private-smoke",
                "text": "secret smoke text",
                "labels": None,
                "label_policy": "partial_unlabeled",
                "split": "smoke",
            }
        ],
        suite_id="secret-private-suite-id",
        label_policy="partial_unlabeled",
    )

    assert main(
        [
            "--suite",
            str(public_path),
            "--private-suite",
            str(private_path),
            "--mode",
            "release",
        ]
    ) == 2
    assert "requires at least one complete-label private holdout case" in capsys.readouterr().err


def test_release_mode_rejects_partial_only_private_holdout(tmp_path, capsys):
    public_path = _write_suite(
        tmp_path / "public.json",
        [{"id": "public-case", "text": "public", "expected_rule_ids": [], "must_not_hit": []}],
    )
    private_path = _write_suite(
        tmp_path / "private.json",
        [
            {
                "id": "private-partial",
                "text": "secret partial text",
                "expected_rule_ids": ["R-EXPECTED"],
                "must_not_hit": [],
                "label_policy": "partial",
                "split": "holdout",
            }
        ],
        suite_id="secret-private-suite-id",
        label_policy="partial",
    )

    assert main(
        [
            "--suite",
            str(public_path),
            "--private-suite",
            str(private_path),
            "--mode",
            "release",
        ]
    ) == 2
    assert "requires at least one complete-label private holdout case" in capsys.readouterr().err


def test_enterprise_manifest_loads_regression_and_unlabeled_smoke_artifacts():
    suite = load_suite(ENTERPRISE_MANIFEST)

    policies = [case.label_policy for case in suite.cases]
    assert suite.suite_id == "enterprise_v1"
    assert policies.count("complete") == 50
    assert policies.count("partial") == 20
    assert policies.count("unlabeled") == 250
    assert suite.manifest["artifacts"]["regression"]["count"] == 70
    assert suite.manifest["artifacts"]["smoke"]["count"] == 250


def test_unlabeled_smoke_executes_without_polluting_quality_metrics(tmp_path):
    cases = [
        {
            "id": "labeled",
            "text": "labeled",
            "expected_rule_ids": ["R-EXPECTED"],
            "must_not_hit": [],
            "label_policy": "complete",
            "split": "regression",
        },
        {
            "id": "smoke",
            "text": "unlabeled",
            "labels": None,
            "label_policy": "partial_unlabeled",
            "split": "smoke",
        },
    ]
    suite = load_suite(_write_suite(tmp_path / "mixed.json", cases))
    report = evaluate_suites(
        [suite],
        hit_resolver=_mapping_resolver(
            {"labeled": {"R-EXPECTED"}, "smoke": {"R-OBSERVED"}}
        ),
    )

    assert report["metrics"]["cases"] == 1
    assert report["metrics"]["micro_precision"] == 1.0
    assert report["review_queue"] == []
    assert report["smoke"]["cases"] == 1
    assert report["smoke"]["passed_cases"] == 1
    assert report["smoke"]["failed_cases"] == 0
    assert report["smoke"]["observed_hits"] == 1


def test_private_suite_case_details_and_labels_are_redacted(tmp_path):
    private_cases = [
        {
            "id": "secret-customer-case",
            "text": "secret contract text",
            "expected_rule_ids": ["R-SECRET"],
            "must_not_hit": ["R-FORBIDDEN"],
        }
    ]
    private_path = _write_suite(
        tmp_path / "private.json",
        private_cases,
        suite_id="private-suite",
    )
    private_payload = json.loads(private_path.read_text(encoding="utf-8"))
    private_payload["manifest"]["artifacts"] = {
        "regression": {"path": "secret/customer/source.jsonl"}
    }
    private_path.write_text(
        json.dumps(private_payload, ensure_ascii=False),
        encoding="utf-8",
    )
    private_suite = load_suite(private_path, private=True)
    report = evaluate_suites(
        [private_suite],
        hit_resolver=_mapping_resolver({"secret-customer-case": {"R-SECRET"}}),
    )

    serialized = json.dumps(report, ensure_ascii=False)
    assert report["cases"] == []
    assert report["sources"]["private_labeled_cases"] == 1
    assert set(report["suites"][0]) == {
        "private",
        "case_count",
        "labeled_case_count",
        "smoke_case_count",
        "metrics",
        "smoke",
        "gate",
    }
    assert "secret-customer-case" not in serialized
    assert "private-suite" not in serialized
    assert "secret/customer/source.jsonl" not in serialized
    assert "R-SECRET" not in serialized
    assert "R-FORBIDDEN" not in serialized


def test_default_cli_runs_enterprise_suite_and_smoke_split(tmp_path):
    output = tmp_path / "enterprise-report.json"

    def resolver(case):
        return set(case.expected_rule_ids)

    assert main(["--output", str(output), "--fail-on-gate"], hit_resolver=resolver) == 0
    report = json.loads(output.read_text(encoding="utf-8"))
    assert report["suites"][0]["suite_id"] == "enterprise_v1"
    assert report["metrics"]["cases"] == 70
    assert report["smoke"]["cases"] == 250
    assert report["sources"] == {
        "public_labeled_cases": 70,
        "private_labeled_cases": 0,
        "public_smoke_cases": 250,
        "private_smoke_cases": 0,
    }


def test_ruleset_identity_is_reproducible_and_does_not_leak_workspace_path():
    identity = RuleEngineHitResolver().identity()

    assert identity["rules_path"] == "rules/general_commercial"
    assert identity["rule_count"] > 0
    assert len(identity["rules_sha256"]) == 64
    assert "E:\\Agent" not in json.dumps(identity)


def test_online_smoke_requires_explicit_opt_in(monkeypatch):
    from eval.smoke_e2e import main as online_smoke_main

    monkeypatch.delenv("ALLOW_ONLINE_SMOKE", raising=False)
    assert online_smoke_main() == 2
