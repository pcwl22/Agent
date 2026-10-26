"""Validate the official archive and separate model inputs from gold labels."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from zipfile import ZipFile

from app.verification.models import EvidenceSpan, GoldLabel, Split, VerificationInput

SOURCE_URL = "https://stanfordnlp.github.io/contract-nli/resources/contract-nli.zip"
SOURCE_PAGE = "https://stanfordnlp.github.io/contract-nli/"
ARCHIVE_SHA256 = "e03fc77bbf8b53e2976a250e81d8a294bc3d5e5fb014521e477dee9340d6287b"
SPLITS: tuple[Split, ...] = ("train", "dev", "test")


@dataclass(frozen=True)
class DatasetSplit:
    name: Split
    inputs: tuple[VerificationInput, ...]
    gold: tuple[GoldLabel, ...]
    member_sha256: str


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def verify_archive(path: Path) -> str:
    digest = sha256_file(path)
    if digest != ARCHIVE_SHA256:
        raise ValueError("archive checksum differs from the pinned official release")
    return digest


def read_member(archive: ZipFile, member: str) -> bytes:
    matches = [item for item in archive.infolist() if item.filename == member]
    if len(matches) != 1 or matches[0].file_size > 100 * 1024 * 1024:
        raise ValueError(f"missing, repeated or oversized archive member: {member}")
    return archive.read(matches[0])


def parse_split(
    payload: dict[str, Any], split: Split, *, member_sha256: str = ""
) -> DatasetSplit:
    if split not in SPLITS:
        raise ValueError("unknown split")
    labels = payload["labels"]
    if not isinstance(labels, dict) or not labels:
        raise ValueError("missing hypotheses")
    documents = payload["documents"]
    if not isinstance(documents, list) or not documents:
        raise ValueError("missing documents")
    tasks = []
    gold = []
    seen_documents: set[str] = set()
    for document in documents:
        if type(document["id"]) is not int:
            raise ValueError("official document ID must be an integer")
        document_id = str(document["id"])
        if document_id in seen_documents:
            raise ValueError("duplicate document ID within split")
        seen_documents.add(document_id)
        text = document["text"]
        if not isinstance(text, str) or not text.strip():
            raise ValueError("document text is empty")
        spans = tuple(
            EvidenceSpan(span_id=i, start=pair[0], end=pair[1])
            for i, pair in enumerate(document["spans"])
            if _valid_pair(pair)
        )
        if not spans:
            raise ValueError("document has no spans")
        annotation_sets = document["annotation_sets"]
        if len(annotation_sets) != 1:
            raise ValueError("only the release's single annotation set is supported")
        annotations = annotation_sets[0]["annotations"]
        if set(annotations) != set(labels):
            raise ValueError("annotations and hypotheses differ")
        digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
        for hypothesis_id in sorted(labels):
            case_id = f"contractnli:{document_id}:{hypothesis_id}"
            task = VerificationInput(
                case_id=case_id,
                document_id=document_id,
                hypothesis_id=hypothesis_id,
                hypothesis=labels[hypothesis_id]["hypothesis"],
                text=text,
                spans=spans,
                source_url=document["url"],
                document_sha256=digest,
            )
            annotation = annotations[hypothesis_id]
            if any(type(item) is not int for item in annotation["spans"]):
                raise ValueError("annotation span IDs must be integers")
            answer = GoldLabel(
                case_id=case_id,
                document_id=document_id,
                hypothesis_id=hypothesis_id,
                split=split,
                label=annotation["choice"],
                evidence_span_ids=tuple(annotation["spans"]),
            )
            if not set(answer.evidence_span_ids) <= {span.span_id for span in spans}:
                raise ValueError("gold cites unknown spans")
            tasks.append(task)
            gold.append(answer)
    return DatasetSplit(split, tuple(tasks), tuple(gold), member_sha256)


def _valid_pair(pair: Any) -> bool:
    if not isinstance(pair, list) or len(pair) != 2:
        raise ValueError("span must contain exactly two offsets")
    return True


def load_archive(path: Path) -> dict[Split, DatasetSplit]:
    verify_archive(path)
    result = {}
    seen_documents: set[str] = set()
    with ZipFile(path) as archive:
        for split in SPLITS:
            data = read_member(archive, f"contract-nli/{split}.json")
            payload = json.loads(data, object_pairs_hook=_unique_object)
            dataset = parse_split(
                payload, split, member_sha256=hashlib.sha256(data).hexdigest()
            )
            ids = {task.document_id for task in dataset.inputs}
            if ids & seen_documents:
                raise ValueError("document IDs overlap official splits")
            seen_documents |= ids
            result[split] = dataset
    return result


def development_subset(dataset: DatasetSplit, count: int = 30) -> DatasetSplit:
    if dataset.name != "dev" or count < 1:
        raise ValueError("smoke selection requires dev data and a positive size")
    ids = {task.document_id for task in dataset.inputs}
    if count > len(ids):
        raise ValueError("requested more dev documents than available")
    # Stable selection independent of gold labels; keep every hypothesis of each document.
    ordered = sorted(
        ids,
        key=lambda value: hashlib.sha256(
            f"contractnli-dev-smoke-v1:{value}".encode()
        ).hexdigest(),
    )
    chosen = set(ordered[:count])
    return DatasetSplit(
        "dev",
        tuple(t for t in dataset.inputs if t.document_id in chosen),
        tuple(g for g in dataset.gold if g.document_id in chosen),
        dataset.member_sha256,
    )
