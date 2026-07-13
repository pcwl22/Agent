import hashlib
import json
from pathlib import Path

import pytest

from eval.cuad_benchmark import (
    CuadDatasetError,
    evaluate_predictions,
    iter_examples,
    validate_manifest,
)


def _dataset(path: Path) -> None:
    path.write_text(
        json.dumps(
            {
                "version": "1.0",
                "data": [
                    {
                        "title": "contract-a",
                        "paragraphs": [
                            {
                                "context": "This is a Supply Agreement.",
                                "qas": [
                                    {
                                        "id": "a__Document Name",
                                        "question": "Document Name",
                                        "answers": [
                                            {"text": "Supply Agreement", "answer_start": 10}
                                        ],
                                        "is_impossible": False,
                                    },
                                    {
                                        "id": "a__Exclusivity",
                                        "question": "Exclusivity",
                                        "answers": [],
                                        "is_impossible": True,
                                    },
                                ],
                            }
                        ],
                    }
                ],
            },
            sort_keys=True,
        ),
        encoding="utf-8",
    )


def test_adapter_keeps_cuad_as_english_span_benchmark(tmp_path: Path) -> None:
    dataset = tmp_path / "test.json"
    _dataset(dataset)

    examples = list(iter_examples(dataset))

    assert [item.id for item in examples] == ["a__Document Name", "a__Exclusivity"]
    assert examples[0].answers == ("Supply Agreement",)
    assert examples[1].answers == ()
    assert not hasattr(examples[0], "rule_id")


def test_evaluation_is_deterministic_and_reports_missing_predictions(tmp_path: Path) -> None:
    dataset = tmp_path / "test.json"
    _dataset(dataset)

    result = evaluate_predictions(dataset, {"a__Document Name": "supply agreement"})

    assert result == {
        "benchmark": "cuad_v1_english_extractive_qa",
        "examples": 2,
        "answered": 1,
        "missing": 1,
        "exact_match": 50.0,
        "token_f1": 50.0,
    }


def test_manifest_validation_fails_closed_on_tampering(tmp_path: Path) -> None:
    dataset = tmp_path / "test.json"
    _dataset(dataset)
    digest = hashlib.sha256(dataset.read_bytes()).hexdigest()
    manifest = tmp_path / "manifest.json"
    manifest.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "dataset_id": "cuad_v1",
                "license": {"spdx": "CC-BY-4.0"},
                "artifacts": [
                    {"path": "test.json", "sha256": digest, "bytes": dataset.stat().st_size}
                ],
            }
        ),
        encoding="utf-8",
    )

    validate_manifest(manifest)
    original = dataset.read_bytes()
    dataset.write_bytes(bytes([original[0] ^ 1]) + original[1:])

    with pytest.raises(CuadDatasetError, match="SHA-256 mismatch"):
        validate_manifest(manifest)
