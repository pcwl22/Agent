"""Data-contract tests for the versioned enterprise evaluation suite."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from app.contract_taxonomy import CONTRACT_TYPE_CODES, infer_contract_type


ROOT = Path(__file__).resolve().parent.parent
SUITE_DIR = ROOT / "eval" / "suites" / "enterprise_v1"
REQUIRED_CASE_FIELDS = {
    "case_id",
    "split",
    "label_policy",
    "contract_type",
    "review_perspective",
    "risk_tags",
    "source",
    "labels",
}
RELEASE_ARTIFACT_SHA256 = {
    "1.1.1": {
        "regression": "0a5688d6a27c118c1257877e5c18e1edb8b5b07ee78c5339554865d382c8f4ac",
        "smoke": "245adf4394823826cb4f459fbdeef1bf06d46ee90d622b1c357a22bbd2897631",
    }
}


def _load_jsonl(path: Path) -> list[dict]:
    lines = path.read_text(encoding="utf-8").splitlines()
    assert lines
    return [json.loads(line) for line in lines]


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_enterprise_suite_manifest_and_artifacts_are_deterministic():
    from scripts.build_enterprise_eval_suite import build_suite

    manifest_path = SUITE_DIR / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    expected_files = build_suite(ROOT)

    assert manifest["schema_version"] == "contract-agent-eval-suite/v1"
    assert manifest["suite_id"] == "enterprise_v1"
    assert manifest["version"] == "1.1.1"
    assert manifest["label_policies"]["complete"]["unlisted_rule_semantics"] == "negative"
    assert manifest["label_policies"]["partial"]["unlisted_rule_semantics"] == "unknown"
    assert manifest["label_policies"]["partial_unlabeled"]["label_status"] == "unlabeled"
    assert manifest["label_policies"]["partial_unlabeled"]["metrics_allowed"] is False
    assert manifest["source_inventory"]["curated"] == {
        "root": "samples",
        "count": 5,
        "formats": {"txt": 5},
    }
    assert manifest["source_inventory"]["synthetic"]["count"] == 45
    assert manifest["source_inventory"]["manually_labeled_real_fixture"]["count"] == 20
    assert manifest["source_inventory"]["real_fixture_smoke"]["count"] == 250
    assert manifest["source_inventory"]["real_fixture_smoke"]["formats"] == {
        "docx": 4,
        "txt": 246,
    }
    assert set(expected_files) == {"manifest.json", "cases.jsonl", "smoke_manifest.jsonl"}
    for name, expected in expected_files.items():
        assert (SUITE_DIR / name).read_bytes() == expected

    for artifact_name, expected_count in (("regression", 70), ("smoke", 250)):
        artifact = manifest["artifacts"][artifact_name]
        artifact_path = ROOT / artifact["path"]
        assert artifact["count"] == expected_count
        assert artifact["sha256"] == _sha256(artifact_path)
        assert artifact["sha256"] == RELEASE_ARTIFACT_SHA256[manifest["version"]][
            artifact_name
        ]


def test_repository_forces_byte_stable_line_endings_for_evaluation_sources():
    attributes = (ROOT / ".gitattributes").read_text(encoding="utf-8")

    assert "* text=auto eol=lf" in attributes
    assert "*.docx binary" in attributes


def test_regression_cases_migrate_existing_complete_labels_without_relabeling():
    from eval.run_eval import _synthetic_eval_cases

    records = _load_jsonl(SUITE_DIR / "cases.jsonl")
    legacy_curated = json.loads((ROOT / "eval" / "eval_set.json").read_text(encoding="utf-8"))[
        "cases"
    ]
    legacy_synthetic = _synthetic_eval_cases()

    assert len(records) == 70
    assert [item["case_id"] for item in records] == sorted(item["case_id"] for item in records)
    assert len({item["case_id"] for item in records}) == 70
    for item in records:
        assert REQUIRED_CASE_FIELDS.issubset(item)
        assert item["split"] == "regression"
        assert item["label_policy"] in {"complete", "partial"}
        assert item["contract_type"] in CONTRACT_TYPE_CODES
        assert item["review_perspective"] in {"neutral", "party_a", "party_b"}
        assert item["risk_tags"] == sorted(set(item["risk_tags"]))
        expected_semantics = "negative" if item["label_policy"] == "complete" else "unknown"
        assert item["labels"]["unlisted_rule_semantics"] == expected_semantics
        assert isinstance(item["labels"]["expected_rule_ids"], list)
        assert isinstance(item["labels"]["must_not_hit"], list)

    curated = {item["input"]["filename"]: item for item in records if item["source"]["kind"] == "curated_fixture"}
    assert set(curated) == {case["file"] for case in legacy_curated}
    for legacy in legacy_curated:
        migrated = curated[legacy["file"]]
        source_path = ROOT / "samples" / legacy["file"]
        assert migrated["input"] == {
            "kind": "project_path",
            "filename": legacy["file"],
            "path": f"samples/{legacy['file']}",
        }
        assert migrated["labels"]["expected_rule_ids"] == legacy["expected_rule_ids"]
        assert migrated["labels"]["must_not_hit"] == legacy["must_not_hit"]
        assert migrated["contract_type"] == infer_contract_type(
            source_path.name,
            source_path.read_text(encoding="utf-8"),
        )[0]
        assert "text" not in migrated["input"]

    synthetic = {item["input"]["filename"]: item for item in records if item["source"]["kind"] == "deterministic_synthetic"}
    assert set(synthetic) == {case["file"] for case in legacy_synthetic}
    for index, legacy in enumerate(legacy_synthetic, start=1):
        migrated = synthetic[legacy["file"]]
        assert migrated["input"]["text"] == legacy["text"]
        assert migrated["labels"]["expected_rule_ids"] == legacy["expected_rule_ids"]
        assert migrated["labels"]["must_not_hit"] == legacy["must_not_hit"]
        assert migrated["source"]["generator_case_index"] == index


def test_manually_labeled_real_positive_cases_are_auditable_and_partial():
    records = _load_jsonl(SUITE_DIR / "cases.jsonl")
    annotations = json.loads(
        (ROOT / "eval" / "annotations" / "real_positive_labels.json").read_text(
            encoding="utf-8"
        )
    )
    real_records = [
        item
        for item in records
        if item["source"]["kind"] == "manually_labeled_real_fixture"
    ]

    assert len(real_records) == 20
    assert {item["labels"]["expected_rule_ids"][0] for item in real_records} == {
        item["rule_id"] for item in annotations["annotations"]
    }
    for item in real_records:
        assert item["label_policy"] == "partial"
        assert item["labels"]["unlisted_rule_semantics"] == "unknown"
        assert len(item["labels"]["expected_rule_ids"]) == 1
        assert item["labels"]["must_not_hit"] == []
        assert item["source"]["derived_from_prediction"] is False
        assert item["source"]["annotation_path"] == "eval/annotations/real_positive_labels.json"
        fixture = ROOT / item["source"]["path"]
        assert fixture.is_file()
        assert item["source"]["byte_size"] == fixture.stat().st_size
        assert item["source"]["content_sha256"] == _sha256(fixture)
        assert item["input"] == {
            "kind": "project_path",
            "filename": fixture.name,
            "path": item["source"]["path"],
        }


def test_real_positive_annotation_source_contains_no_prediction_derived_labels():
    payload = json.loads(
        (ROOT / "eval" / "annotations" / "real_positive_labels.json").read_text(
            encoding="utf-8"
        )
    )

    assert payload["schema_version"] == "contract-agent-real-positive-annotations/v1"
    assert len(payload["annotations"]) == 20
    assert len({item["rule_id"] for item in payload["annotations"]}) == 20
    assert all(item["review"]["derived_from_prediction"] is False for item in payload["annotations"])


def test_every_active_rule_has_a_positive_regression_label():
    from app.rule_engine import RuleEngine

    records = _load_jsonl(SUITE_DIR / "cases.jsonl")
    labeled_rule_ids = {
        rule_id
        for item in records
        for rule_id in item["labels"]["expected_rule_ids"]
    }
    active_rule_ids = {
        str(rule["id"])
        for rule in RuleEngine("rules/general_commercial").rules
    }

    assert len(active_rule_ids) == 40
    assert labeled_rule_ids == active_rule_ids


def test_real_fixture_smoke_manifest_is_unlabeled_reference_only():
    records = _load_jsonl(SUITE_DIR / "smoke_manifest.jsonl")
    fixture_root = ROOT / "tests" / "fixtures" / "contracts" / "real"
    expected_paths = sorted(
        path.relative_to(ROOT).as_posix()
        for path in fixture_root.rglob("*")
        if path.is_file()
    )

    assert len(records) == 250
    assert len({item["case_id"] for item in records}) == 250
    assert [item["source"]["path"] for item in records] == expected_paths
    for item in records:
        assert set(item) == REQUIRED_CASE_FIELDS | {"label_status"}
        assert item["split"] == "smoke"
        assert item["label_policy"] == "partial_unlabeled"
        assert item["label_status"] == "unlabeled"
        assert item["labels"] is None
        assert item["contract_type"] in CONTRACT_TYPE_CODES
        assert item["review_perspective"] == "neutral"
        assert item["risk_tags"] == []
        assert set(item["source"]) == {
            "kind",
            "path",
            "file_format",
            "byte_size",
            "content_sha256",
        }
        assert item["source"]["kind"] == "real_fixture_reference"
        relative = Path(item["source"]["path"])
        assert not relative.is_absolute()
        assert ":" not in item["source"]["path"]
        fixture = ROOT / relative
        assert fixture.is_file()
        assert item["source"]["byte_size"] == fixture.stat().st_size
        assert item["source"]["content_sha256"] == _sha256(fixture)
        serialized = json.dumps(item, ensure_ascii=False).lower()
        for forbidden in (
            "expected_rule_ids",
            "must_not_hit",
            "observed_rule_ids",
            "model_output",
            "prediction",
            "full_text",
            '"text"',
        ):
            assert forbidden not in serialized
