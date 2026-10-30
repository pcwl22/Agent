"""Prepare train/dev and a deterministic dev smoke set from the pinned archive."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from zipfile import ZipFile

from eval.contract_nli.dataset import (
    SOURCE_PAGE,
    SOURCE_URL,
    DatasetSplit,
    development_subset,
    load_archive,
    read_member,
    sha256_file,
)


def write_json(path: Path, value: object) -> None:
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )


def write_split(root: Path, name: str, dataset: DatasetSplit) -> dict:
    target = root / name
    target.mkdir(parents=True, exist_ok=True)
    for filename, items in (
        ("inputs.jsonl", dataset.inputs),
        ("gold.jsonl", dataset.gold),
    ):
        with (target / filename).open("w", encoding="utf-8", newline="\n") as stream:
            for item in items:
                stream.write(item.model_dump_json() + "\n")
    document_ids = sorted({t.document_id for t in dataset.inputs}, key=int)
    result = {
        "split": dataset.name,
        "documents": len(document_ids),
        "cases": len(dataset.inputs),
        "document_ids": document_ids,
        "label_counts": dict(Counter(g.label for g in dataset.gold)),
        "source_member_sha256": dataset.member_sha256,
        "inputs_sha256": sha256_file(target / "inputs.jsonl"),
        "gold_sha256": sha256_file(target / "gold.jsonl"),
    }
    write_json(target / "manifest.json", result)
    return result


def _shingles(text: str) -> set[tuple[str, ...]]:
    words = re.findall(r"\w+", text.casefold())
    return {tuple(words[i : i + 5]) for i in range(max(0, len(words) - 4))}


def audit_overlap(datasets: dict[str, DatasetSplit]) -> dict:
    """Audit all splits mechanically, without exposing test labels or quotations."""
    documents = {}
    for split, dataset in datasets.items():
        for task in dataset.inputs:
            documents[(split, task.document_id)] = task
    exact: dict[str, list] = defaultdict(list)
    sources: dict[str, list] = defaultdict(list)
    for identity, task in documents.items():
        digest = hashlib.sha256("".join(task.text.split()).encode()).hexdigest()
        exact[digest].append(list(identity))
        if task.source_url.strip():
            sources[task.source_url.strip()].append(list(identity))
    # Candidate generation by shared 5-word shingles; exact Jaccard for candidates.
    inverted: dict[tuple[str, ...], list[int]] = defaultdict(list)
    keys = list(documents)
    sets = [_shingles(documents[key].text) for key in keys]
    for index, shingles in enumerate(sets):
        for shingle in shingles:
            inverted[shingle].append(index)
    intersections: Counter[tuple[int, int]] = Counter()
    for postings in inverted.values():
        for offset, left in enumerate(postings):
            for right in postings[offset + 1 :]:
                intersections[(left, right)] += 1
    near = []
    for (left, right), intersection in intersections.items():
        union = len(sets[left]) + len(sets[right]) - intersection
        similarity = intersection / union if union else 0.0
        if similarity >= 0.8:
            near.append(
                {
                    "left": list(keys[left]),
                    "right": list(keys[right]),
                    "jaccard": round(similarity, 6),
                    "cross_split": keys[left][0] != keys[right][0],
                }
            )
    return {
        "scope": "mechanical provenance audit only; official splits retained",
        "normalized_exact_groups": [
            group for group in exact.values() if len(group) > 1
        ],
        "same_source_groups": [group for group in sources.values() if len(group) > 1],
        "near_duplicate_method": "casefold Unicode word 5-shingles, exact Jaccard >= 0.8; heuristic, not exhaustive semantic detection",
        "near_duplicate_pairs": sorted(
            near, key=lambda row: (row["left"], row["right"])
        ),
    }


def prepare(archive: Path, output: Path, *, smoke_documents: int = 30) -> dict:
    # Never replace a previous run. Inputs and gold are separate artifacts, not an OS permission boundary.
    if output.exists():
        raise ValueError("output already exists; choose a new directory")
    datasets = load_archive(archive)
    smoke = development_subset(datasets["dev"], smoke_documents)
    overlap = audit_overlap(datasets)
    output.mkdir(parents=True)
    result = {
        "schema_version": "contractnli-preparation/v1",
        "source_url": SOURCE_URL,
        "source_page": SOURCE_PAGE,
        "release": "2021-10-05",
        "license": "CC-BY-4.0",
        "archive_sha256": sha256_file(archive),
        "prepared_at": datetime.now(timezone.utc).isoformat(),
        "offsets": "Python Unicode code points, zero-based, end-exclusive; original text unchanged",
        "smoke_selection": "first N dev document IDs ordered by sha256(contractnli-dev-smoke-v1:<id>); no gold-based selection",
        "splits": {},
        "test": {
            "state": "not exported; raw archive retained for protocol-frozen evaluation",
            "documents": len({t.document_id for t in datasets["test"].inputs}),
            "member_sha256": datasets["test"].member_sha256,
        },
    }
    for name, dataset in (
        ("train", datasets["train"]),
        ("dev", datasets["dev"]),
        ("dev_smoke", smoke),
    ):
        result["splits"][name] = write_split(output, name, dataset)
    with ZipFile(archive) as source:
        for name in ("LICENSE", "TERMS", "README.md"):
            (output / name).write_bytes(read_member(source, f"contract-nli/{name}"))
    write_json(output / "overlap_audit.json", overlap)
    result["overlap_audit_sha256"] = sha256_file(output / "overlap_audit.json")
    write_json(output / "manifest.json", result)
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--smoke-documents", type=int, default=30)
    args = parser.parse_args()
    result = prepare(args.archive, args.output, smoke_documents=args.smoke_documents)
    print(
        json.dumps(
            {
                "output": str(args.output),
                "splits": {
                    name: {
                        key: value[key]
                        for key in ("documents", "cases", "label_counts")
                    }
                    for name, value in result["splits"].items()
                },
                "test_exported": False,
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
