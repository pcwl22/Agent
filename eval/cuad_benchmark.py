"""Isolated CUAD v1 extractive-QA benchmark adapter.

This module intentionally has no dependency on ``app.agent`` or the Chinese
rule taxonomy. CUAD labels remain English span-extraction benchmark labels.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import string
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator, Mapping


class CuadDatasetError(ValueError):
    pass


@dataclass(frozen=True)
class CuadExample:
    id: str
    title: str
    question: str
    context: str
    answers: tuple[str, ...]


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def validate_manifest(manifest_path: Path) -> dict:
    manifest_path = Path(manifest_path)
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("schema_version") != 1 or manifest.get("dataset_id") != "cuad_v1":
        raise CuadDatasetError("unsupported CUAD manifest")
    if manifest.get("license", {}).get("spdx") != "CC-BY-4.0":
        raise CuadDatasetError("CUAD license metadata is missing")
    for artifact in manifest.get("artifacts", []):
        path = manifest_path.parent / artifact["path"]
        if not path.is_file():
            raise CuadDatasetError(f"missing artifact: {artifact['path']}")
        if path.stat().st_size != artifact["bytes"]:
            raise CuadDatasetError(f"size mismatch: {artifact['path']}")
        if _sha256(path) != artifact["sha256"]:
            raise CuadDatasetError(f"SHA-256 mismatch: {artifact['path']}")
    return manifest


def iter_examples(dataset_path: Path) -> Iterator[CuadExample]:
    payload = json.loads(Path(dataset_path).read_text(encoding="utf-8"))
    if not isinstance(payload.get("data"), list):
        raise CuadDatasetError("invalid CUAD/SQuAD dataset")
    for contract in payload["data"]:
        for paragraph in contract.get("paragraphs", []):
            context = paragraph.get("context", "")
            for qa in paragraph.get("qas", []):
                yield CuadExample(
                    id=qa["id"],
                    title=contract.get("title", ""),
                    question=qa.get("question", ""),
                    context=context,
                    answers=tuple(answer["text"] for answer in qa.get("answers", [])),
                )


def _normalize(text: str) -> str:
    text = text.lower()
    text = "".join(char for char in text if char not in string.punctuation)
    text = re.sub(r"\b(a|an|the)\b", " ", text)
    return " ".join(text.split())


def _f1(prediction: str, answer: str) -> float:
    predicted = _normalize(prediction).split()
    expected = _normalize(answer).split()
    if not predicted or not expected:
        return float(predicted == expected)
    overlap = sum((Counter(predicted) & Counter(expected)).values())
    if not overlap:
        return 0.0
    precision = overlap / len(predicted)
    recall = overlap / len(expected)
    return 2 * precision * recall / (precision + recall)


def evaluate_predictions(dataset_path: Path, predictions: Mapping[str, str]) -> dict:
    exact_total = f1_total = 0.0
    examples = answered = 0
    for example in iter_examples(dataset_path):
        examples += 1
        if example.id not in predictions:
            continue
        answered += 1
        prediction = str(predictions[example.id])
        gold = example.answers or ("",)
        exact_total += max(float(_normalize(prediction) == _normalize(answer)) for answer in gold)
        f1_total += max(_f1(prediction, answer) for answer in gold)
    divisor = examples or 1
    return {
        "benchmark": "cuad_v1_english_extractive_qa",
        "examples": examples,
        "answered": answered,
        "missing": examples - answered,
        "exact_match": round(100 * exact_total / divisor, 4),
        "token_f1": round(100 * f1_total / divisor, 4),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, default=Path("data/external/cuad/manifest.json"))
    parser.add_argument("--dataset", type=Path, default=Path("data/external/cuad/test.json"))
    parser.add_argument("--predictions", type=Path, required=True)
    args = parser.parse_args()
    validate_manifest(args.manifest)
    predictions = json.loads(args.predictions.read_text(encoding="utf-8"))
    print(json.dumps(evaluate_predictions(args.dataset, predictions), ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
