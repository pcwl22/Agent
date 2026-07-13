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
    "1.0.0": {
        "regression": "3cf1f3260f134bea96295e1800d59d648981b9fe9467d9ee7ecdc8f587d405df",
        "smoke": "f7be1cc5be3bde214eb6b205a750f79c1ead3c0e41c96319ed8b3a27e22278ce",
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
    assert manifest["version"] == "1.0.0"
    assert manifest["label_policies"]["complete"]["unlisted_rule_semantics"] == "negative"
    assert manifest["label_policies"]["partial_unlabeled"]["label_status"] == "unlabeled"
    assert manifest["label_policies"]["partial_unlabeled"]["metrics_allowed"] is False
    assert manifest["source_inventory"]["curated"] == {
        "root": "samples",
        "count": 5,
        "formats": {"txt": 5},
    }
    assert manifest["source_inventory"]["synthetic"]["count"] == 45
    assert manifest["source_inventory"]["real_fixture_smoke"]["count"] == 250
    assert manifest["source_inventory"]["real_fixture_smoke"]["formats"] == {
        "docx": 4,
        "txt": 246,
    }
    assert set(expected_files) == {"manifest.json", "cases.jsonl", "smoke_manifest.jsonl"}
    for name, expected in expected_files.items():
        assert (SUITE_DIR / name).read_bytes() == expected

    for artifact_name, expected_count in (("regression", 50), ("smoke", 250)):
        artifact = manifest["artifacts"][artifact_name]
        artifact_path = ROOT / artifact["path"]
        assert artifact["count"] == expected_count
        assert artifact["sha256"] == _sha256(artifact_path)
        assert artifact["sha256"] == RELEASE_ARTIFACT_SHA256[manifest["version"]][
            artifact_name
        ]


def test_regression_cases_migrate_existing_complete_labels_without_relabeling():
    from eval.run_eval import _synthetic_eval_cases

    records = _load_jsonl(SUITE_DIR / "cases.jsonl")
    legacy_curated = json.loads((ROOT / "eval" / "eval_set.json").read_text(encoding="utf-8"))[
        "cases"
    ]
    legacy_synthetic = _synthetic_eval_cases()

    assert len(records) == 50
    assert [item["case_id"] for item in records] == sorted(item["case_id"] for item in records)
    assert len({item["case_id"] for item in records}) == 50
    for item in records:
        assert REQUIRED_CASE_FIELDS.issubset(item)
        assert item["split"] == "regression"
        assert item["label_policy"] == "complete"
        assert item["contract_type"] in CONTRACT_TYPE_CODES
        assert item["review_perspective"] in {"neutral", "party_a", "party_b"}
        assert item["risk_tags"] == sorted(set(item["risk_tags"]))
        assert item["labels"]["unlisted_rule_semantics"] == "negative"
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
