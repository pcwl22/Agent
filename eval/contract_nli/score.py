"""Score saved predictions against prepared, hash-verified inputs and gold."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from app.verification.models import GoldLabel, VerificationInput
from eval.contract_nli.dataset import _unique_object, sha256_file
from eval.contract_nli.prepare import write_json
from eval.contract_nli.scoring import score_predictions


def read_jsonl(path: Path) -> list[dict]:
    with path.open(encoding="utf-8") as stream:
        return [
            json.loads(line, object_pairs_hook=_unique_object)
            for line in stream
            if line.strip()
        ]


def score_files(dataset: Path, predictions: Path, output: Path) -> dict:
    if output.exists():
        raise ValueError("output already exists; choose a new report path")
    manifest = json.loads((dataset / "manifest.json").read_text(encoding="utf-8"))
    for filename, key in (
        ("inputs.jsonl", "inputs_sha256"),
        ("gold.jsonl", "gold_sha256"),
    ):
        if sha256_file(dataset / filename) != manifest[key]:
            raise ValueError(f"prepared file checksum mismatch: {filename}")
    tasks = [
        VerificationInput.model_validate(row)
        for row in read_jsonl(dataset / "inputs.jsonl")
    ]
    gold = [GoldLabel.model_validate(row) for row in read_jsonl(dataset / "gold.jsonl")]
    if any(answer.split != manifest["split"] for answer in gold):
        raise ValueError("gold split differs from manifest")
    report = score_predictions(tasks, gold, read_jsonl(predictions))
    report["provenance"] = {
        "dataset_manifest_sha256": sha256_file(dataset / "manifest.json"),
        "inputs_sha256": manifest["inputs_sha256"],
        "gold_sha256": manifest["gold_sha256"],
        "predictions_sha256": sha256_file(predictions),
        "split": manifest["split"],
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    write_json(output, report)
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, required=True)
    parser.add_argument("--predictions", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    report = score_files(args.dataset, args.predictions, args.output)
    print(json.dumps(report["metrics"], indent=2))


if __name__ == "__main__":
    main()
