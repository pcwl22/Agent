import copy
import hashlib
import json
from zipfile import ZipFile

import pytest

from app.verification.models import VerificationInput
from eval.contract_nli import dataset as module
from eval.contract_nli.dataset import development_subset, load_archive, parse_split
from eval.contract_nli.prepare import audit_overlap, prepare


def test_input_serialization_contains_no_answers(dataset):
    for task in dataset.inputs:
        data = task.model_dump(mode="json")
        assert set(data) == {
            "schema_version",
            "case_id",
            "document_id",
            "hypothesis_id",
            "hypothesis",
            "text",
            "spans",
            "source_url",
            "document_sha256",
        }
        for span in task.spans:
            assert task.text[span.start : span.end]


@pytest.mark.parametrize(
    "fault",
    [
        "bad_bounds",
        "bool_offset",
        "missing_annotation",
        "invalid_label",
        "missing_evidence",
        "neutral_evidence",
        "unknown_evidence",
        "duplicate_evidence",
        "bool_evidence",
        "duplicate_document",
        "multiple_annotations",
        "extra_offset",
    ],
)
def test_rejects_corrupt_dataset(source_payload, fault):
    doc = source_payload["documents"][0]
    annotation = doc["annotation_sets"][0]["annotations"]["h1"]
    if fault == "bad_bounds":
        doc["spans"][0][1] = 10000
    elif fault == "bool_offset":
        doc["spans"][0][0] = False
    elif fault == "missing_annotation":
        del doc["annotation_sets"][0]["annotations"]["h3"]
    elif fault == "invalid_label":
        annotation["choice"] = "Maybe"
    elif fault == "missing_evidence":
        annotation["spans"] = []
    elif fault == "neutral_evidence":
        annotation["choice"] = "NotMentioned"
    elif fault == "unknown_evidence":
        annotation["spans"] = [1000]
    elif fault == "duplicate_evidence":
        annotation["spans"] = [0, 0]
    elif fault == "bool_evidence":
        annotation["spans"] = [False]
    elif fault == "duplicate_document":
        source_payload["documents"].append(copy.deepcopy(doc))
    elif fault == "multiple_annotations":
        doc["annotation_sets"].append(copy.deepcopy(doc["annotation_sets"][0]))
    else:
        doc["spans"][0].append(3)
    with pytest.raises(ValueError):
        parse_split(source_payload, "dev")


def test_original_unicode_and_offsets_preserved(source_payload):
    doc = source_payload["documents"][0]
    doc["text"] = "甲方🙂\r\n乙方。"
    doc["spans"] = [[0, 3], [5, 8]]
    task = parse_split(source_payload, "dev").inputs[0]
    assert task.text == "甲方🙂\r\n乙方。"
    assert task.text[task.spans[1].start : task.spans[1].end] == "乙方。"
    assert task.document_sha256 == hashlib.sha256(doc["text"].encode()).hexdigest()


def test_input_hash_and_gold_injection_rejected(dataset):
    data = dataset.inputs[0].model_dump()
    data["label"] = "Entailment"
    with pytest.raises(ValueError):
        VerificationInput.model_validate(data)
    del data["label"]
    data["text"] += " changed"
    with pytest.raises(ValueError, match="hash mismatch"):
        VerificationInput.model_validate(data)


def test_smoke_selection_is_by_document_and_independent_of_gold(source_payload):
    original = source_payload["documents"][0]
    source_payload["documents"] = [
        dict(copy.deepcopy(original), id=i) for i in range(1, 8)
    ]
    full = parse_split(source_payload, "dev")
    subset = development_subset(full, 3)
    assert len(subset.inputs) == 9
    chosen = {task.document_id for task in subset.inputs}
    source_payload["documents"].reverse()
    for doc in source_payload["documents"]:
        doc["annotation_sets"][0]["annotations"]["h1"]["choice"] = "Contradiction"
    other = development_subset(parse_split(source_payload, "dev"), 3)
    assert chosen == {task.document_id for task in other.inputs}
    with pytest.raises(ValueError):
        development_subset(parse_split(source_payload, "test"), 3)
    with pytest.raises(ValueError):
        development_subset(full, 99)


def make_archive(tmp_path, source_payload, monkeypatch, *, duplicate_id=False):
    path = tmp_path / "synthetic.zip"
    with ZipFile(path, "w") as archive:
        for i, split in enumerate(("train", "dev", "test")):
            payload = copy.deepcopy(source_payload)
            payload["documents"][0]["id"] = 1 if duplicate_id else i + 1
            archive.writestr(f"contract-nli/{split}.json", json.dumps(payload))
        for name in ("LICENSE", "TERMS", "README.md"):
            archive.writestr(f"contract-nli/{name}", "Synthetic fixture")
    monkeypatch.setattr(module, "ARCHIVE_SHA256", module.sha256_file(path))
    return path


def test_archive_hash_and_split_identity_are_enforced(
    tmp_path, source_payload, monkeypatch
):
    archive = make_archive(tmp_path, source_payload, monkeypatch, duplicate_id=True)
    with pytest.raises(ValueError, match="overlap"):
        load_archive(archive)
    archive.write_bytes(archive.read_bytes() + b"tampered")
    with pytest.raises(ValueError, match="checksum"):
        load_archive(archive)


def test_preparation_separates_gold_preserves_license_and_leaves_test_unexported(
    tmp_path, source_payload, monkeypatch
):
    archive = make_archive(tmp_path, source_payload, monkeypatch)
    output = tmp_path / "prepared"
    result = prepare(archive, output, smoke_documents=1)
    assert result["splits"]["dev_smoke"]["cases"] == 3
    assert (output / "LICENSE").read_text() == "Synthetic fixture"
    assert not (output / "test").exists()
    inputs = (output / "dev" / "inputs.jsonl").read_text()
    assert '"label"' not in inputs and '"evidence_span_ids"' not in inputs
    with pytest.raises(ValueError, match="already exists"):
        prepare(archive, output, smoke_documents=1)


def test_overlap_audit_detects_cross_split_duplicate_without_labels(source_payload):
    train = parse_split(source_payload, "train")
    source_payload["documents"][0]["id"] = 2
    dev = parse_split(source_payload, "dev")
    report = audit_overlap({"train": train, "dev": dev})
    assert report["normalized_exact_groups"] == [[["train", "1"], ["dev", "2"]]]
    assert report["near_duplicate_pairs"][0]["cross_split"]
    assert report["near_duplicate_pairs"][0]["jaccard"] == 1.0
    assert "Entailment" not in json.dumps(report)
