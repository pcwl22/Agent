import base64
from copy import deepcopy
import json
from types import SimpleNamespace

import pytest

from app.services.real_sample_labels import real_sample_label_fingerprint
from eval.suite import dataset_sha256, load_suite
from scripts import private_holdout as holdout


@pytest.fixture
def evidence():
    # Test-only fiction: never exported or installed as release evidence.
    text = "测试专用虚构保留合同，服务费用按独立验收后的约定期限支付。"
    sample = {
        "sample_id": "test-only", "name": "unit fixture", "source_label": "unit-test-fiction",
        "redacted_text": text, "expected_rule_ids": ["R003"], "must_not_hit": [],
        "source_refs": ["test-fixture"], "split": "holdout", "created_at": "2026-01-01T00:00:00Z",
        "label_provenance": {
            "policy": "complete", "status": "verified", "source": "manual", "derived_from_prediction": False,
            "label_fingerprint": real_sample_label_fingerprint(text, ["R003"], []),
            "labeled_by": "fixture-maker", "labeled_at": "2026-01-01T00:00:00Z",
            "verified_by": "fixture-checker", "verified_at": "2026-01-02T00:00:00Z",
        },
    }
    attestation = {
        "schema": holdout.ATTESTATION_SCHEMA, "tenant_id": "fixture-tenant", "sample_ids": ["test-only"],
        "real_contracts": True, "never_used_for_tuning": True,
        "approved_by": "fixture-curator", "approved_at": "2026-01-03T00:00:00Z",
    }
    return sample, attestation


def export(evidence):
    sample, attestation = evidence
    return holdout.export_payload([sample], attestation=attestation, tenant_id="fixture-tenant", suite_id="test-only", version="1")


def test_exported_payload_round_trips_without_external_files(evidence, tmp_path):
    payload = export(evidence)
    path = tmp_path / "holdout.json"
    holdout.write_private(path, payload)
    suite = load_suite(path, private=True, allow_legacy=False)
    assert len(suite.cases) == 1
    assert suite.cases[0].source_path is None
    assert json.loads(base64.b64decode(holdout.secret_bytes(payload))) == payload
    with pytest.raises(FileExistsError):
        holdout.write_private(path, payload)


@pytest.mark.parametrize("split", ["validation", "train", "quarantine"])
def test_validation_and_training_samples_are_never_promoted(evidence, split):
    evidence[0]["split"] = split
    with pytest.raises(holdout.HoldoutError, match="No eligible"):
        export(evidence)


@pytest.mark.parametrize("change", [
    {"policy": "partial"}, {"status": "provisional"}, {"derived_from_prediction": True},
    {"source": "feedback"}, {"verified_by": "fixture-maker"}, {"verified_by": " fixture-maker "},
    {"label_fingerprint": "0" * 64}, {"verified_at": "2025-01-01T00:00:00Z"},
    {"labeled_at": "2026-01-01"},
])
def test_export_rejects_ineligible_provenance(evidence, change):
    evidence[0]["label_provenance"].update(change)
    with pytest.raises(holdout.HoldoutError):
        export(evidence)


def test_no_sources_or_no_attestation_cannot_be_exported(evidence):
    evidence[0]["source_refs"] = []
    with pytest.raises(holdout.HoldoutError, match="source references"):
        export(evidence)
    evidence[0]["source_refs"] = ["fixture"]
    evidence[1]["never_used_for_tuning"] = False
    with pytest.raises(holdout.HoldoutError, match="independence"):
        export(evidence)


def test_validation_rejects_changed_labels_even_with_new_dataset_hash(evidence):
    payload = export(evidence)
    payload["cases"][0]["expected_rule_ids"] = ["R004"]
    payload["manifest"]["dataset_sha256"] = dataset_sha256(payload["cases"])
    with pytest.raises(holdout.HoldoutError, match="fingerprint"):
        holdout.validate_payload(payload)


def test_public_reuse_duplicates_and_secret_size_are_rejected(evidence, monkeypatch):
    payload = export(evidence)
    monkeypatch.setattr(holdout, "public_text_hashes", lambda: {holdout._text_hash(payload["cases"][0]["text"])})
    with pytest.raises(holdout.HoldoutError, match="overlaps"):
        holdout.validate_payload(payload)
    monkeypatch.setattr(holdout, "public_text_hashes", lambda: set())
    monkeypatch.setattr(holdout, "MAX_SECRET_BYTES", 100)
    with pytest.raises(holdout.HoldoutError, match="48 KiB"):
        holdout.secret_bytes(payload)
    duplicate = deepcopy(payload["cases"][0])
    duplicate["case_id"] = "second-fixture"
    payload["cases"].append(duplicate)
    payload["manifest"]["holdout_attestation"]["sample_ids"].append("second-fixture")
    payload["manifest"]["dataset_sha256"] = dataset_sha256(payload["cases"])
    with pytest.raises(holdout.HoldoutError, match="Duplicate holdout contract"):
        holdout.validate_payload(payload)


def test_invalid_private_input_does_not_leak_content(tmp_path, capsys):
    path = tmp_path / "private.json"
    path.write_text('{"secret-customer-text": "SECRET-LABEL"}', encoding="utf-8")
    assert holdout.main(["validate", "--input", str(path)]) == 1
    output = capsys.readouterr()
    assert "SECRET" not in output.out + output.err


def test_holdout_cannot_weaken_quality_gate(evidence):
    payload = export(evidence)
    payload["manifest"]["quality_gates"] = {"min_micro_recall": 0}
    with pytest.raises(holdout.HoldoutError, match="quality thresholds"):
        holdout.validate_payload(payload)


def test_secret_upload_uses_stdin_and_aggregate_logs(evidence, tmp_path, monkeypatch, capsys):
    payload = export(evidence)
    source = tmp_path / "private.json"
    source.write_bytes(holdout.canonical_json_bytes(payload))
    calls = []
    def run(command, **kwargs):
        calls.append((command, kwargs))
        return SimpleNamespace(returncode=0)
    monkeypatch.setattr(holdout.subprocess, "run", run)
    assert holdout.main(["upload", "--input", str(source), "--repo", "fixture/repository"]) == 0
    assert calls[0][0] == ["gh", "secret", "set", "PRIVATE_HOLDOUT_B64", "--repo", "fixture/repository"]
    assert json.loads(base64.b64decode(calls[0][1]["input"])) == payload
    captured = capsys.readouterr()
    assert payload["cases"][0]["text"] not in captured.out + captured.err
    assert "test-only" not in captured.out + captured.err
