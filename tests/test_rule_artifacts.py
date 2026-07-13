from __future__ import annotations

import base64
from copy import deepcopy
from types import SimpleNamespace

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from app.rule_artifacts import (
    RuleArtifactError,
    build_rule_artifact_manifest,
    canonical_sha256,
    create_rule_artifact_attestation,
    verify_rule_version_artifact,
)


def _key_config(*, production: bool = True):
    private_key = Ed25519PrivateKey.generate()
    public_key = private_key.public_key()
    return SimpleNamespace(
        is_production=production,
        rule_artifact_signing_key_id="rules-prod-2026-01",
        rule_artifact_signing_private_key_base64=base64.b64encode(
            private_key.private_bytes(
                serialization.Encoding.Raw,
                serialization.PrivateFormat.Raw,
                serialization.NoEncryption(),
            )
        ).decode("ascii"),
        rule_artifact_signing_public_key_base64=base64.b64encode(
            public_key.public_bytes(
                serialization.Encoding.Raw,
                serialization.PublicFormat.Raw,
            )
        ).decode("ascii"),
        rule_artifact_signing_private_key_file="",
        rule_artifact_signing_public_key_file="",
    )


def _pem_file_config(tmp_path, *, production: bool = True):
    private_key = Ed25519PrivateKey.generate()
    private_path = tmp_path / "rules-private.pem"
    public_path = tmp_path / "rules-public.pem"
    private_path.write_bytes(
        private_key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    public_path.write_bytes(
        private_key.public_key().public_bytes(
            serialization.Encoding.PEM,
            serialization.PublicFormat.SubjectPublicKeyInfo,
        )
    )
    return SimpleNamespace(
        is_production=production,
        rule_artifact_signing_key_id="rules-prod-file-2026-01",
        rule_artifact_signing_private_key_base64="",
        rule_artifact_signing_public_key_base64="",
        rule_artifact_signing_private_key_file=str(private_path),
        rule_artifact_signing_public_key_file=str(public_path),
    )


def _version(config):
    snapshot = {
        "version": "rules-20260710-120000-test01",
        "contract_type": "general_commercial",
        "aliases": {"乙方": "服务方", "甲方": "客户"},
        "rules": [{"id": "R-2", "enabled": True}, {"id": "R-1", "enabled": False}],
    }
    manifest = build_rule_artifact_manifest(
        snapshot=snapshot,
        version_id=snapshot["version"],
        parent_version_id="rules-parent",
        base_revision=42,
        iteration_id="iter-001",
        evaluation_artifact_sha256="a" * 64,
    )
    version = {
        "version_id": snapshot["version"],
        "snapshot": snapshot,
        "parent_version_id": "rules-parent",
        "iteration_id": "iter-001",
        "base_revision": 42,
        "evaluation_artifact_sha256": "a" * 64,
        "artifact_attestation": create_rule_artifact_attestation(manifest, config=config),
    }
    return version, snapshot


def test_canonical_digest_is_stable_across_mapping_order():
    left = {"z": [3, {"b": 2, "a": "合同"}], "a": {"enabled": True, "value": None}}
    right = {"a": {"value": None, "enabled": True}, "z": [3, {"a": "合同", "b": 2}]}

    assert canonical_sha256(left) == canonical_sha256(right)
    assert len(canonical_sha256(left)) == 64


def test_signed_rule_artifact_verifies_and_exposes_identity():
    config = _key_config()
    version, snapshot = _version(config)

    identity = verify_rule_version_artifact(version, snapshot, config=config)

    assert identity["status"] == "signed"
    assert identity["key_id"] == "rules-prod-2026-01"
    assert identity["manifest_sha256"] == version["artifact_attestation"]["manifest_sha256"]
    assert identity["snapshot_sha256"] == canonical_sha256(snapshot)


def test_pem_file_rule_artifact_signs_and_verifies(tmp_path):
    config = _pem_file_config(tmp_path)
    version, snapshot = _version(config)

    identity = verify_rule_version_artifact(version, snapshot, config=config)

    assert identity["status"] == "signed"
    assert identity["key_id"] == "rules-prod-file-2026-01"


@pytest.mark.parametrize("target", ["snapshot", "manifest", "signature"])
def test_signed_rule_artifact_rejects_tampering(target):
    config = _key_config()
    version, snapshot = _version(config)
    tampered_version = deepcopy(version)
    tampered_snapshot = deepcopy(snapshot)
    if target == "snapshot":
        tampered_snapshot["rules"][0]["enabled"] = False
    elif target == "manifest":
        tampered_version["artifact_attestation"]["manifest"]["base_revision"] = 43
    else:
        tampered_version["artifact_attestation"]["signature_base64"] = base64.b64encode(
            b"x" * 64
        ).decode("ascii")

    with pytest.raises(RuleArtifactError):
        verify_rule_version_artifact(tampered_version, tampered_snapshot, config=config)


def test_signed_rule_artifact_rejects_wrong_key_and_key_id():
    signing_config = _key_config()
    version, snapshot = _version(signing_config)
    wrong_key = _key_config()
    wrong_key.rule_artifact_signing_key_id = signing_config.rule_artifact_signing_key_id

    with pytest.raises(RuleArtifactError, match="signature"):
        verify_rule_version_artifact(version, snapshot, config=wrong_key)

    wrong_id = deepcopy(signing_config)
    wrong_id.rule_artifact_signing_key_id = "rules-other-key"
    with pytest.raises(RuleArtifactError, match="key_id"):
        verify_rule_version_artifact(version, snapshot, config=wrong_id)


def test_development_unsigned_is_explicit_but_production_fails_closed():
    empty_dev = SimpleNamespace(
        is_production=False,
        rule_artifact_signing_key_id="",
        rule_artifact_signing_private_key_base64="",
        rule_artifact_signing_public_key_base64="",
        rule_artifact_signing_private_key_file="",
        rule_artifact_signing_public_key_file="",
    )
    snapshot = {"version": "rules-dev", "rules": []}
    manifest = build_rule_artifact_manifest(
        snapshot=snapshot,
        version_id="rules-dev",
        parent_version_id=None,
        base_revision=1,
        iteration_id="iter-dev",
        evaluation_artifact_sha256="b" * 64,
    )
    attestation = create_rule_artifact_attestation(manifest, config=empty_dev)
    version = {
        "version_id": "rules-dev",
        "snapshot": snapshot,
        "parent_version_id": None,
        "iteration_id": "iter-dev",
        "base_revision": 1,
        "evaluation_artifact_sha256": "b" * 64,
        "artifact_attestation": attestation,
    }

    assert attestation["status"] == "unsigned"
    assert attestation["signature_base64"] is None
    assert verify_rule_version_artifact(version, snapshot, config=empty_dev)["status"] == "unsigned"

    production = deepcopy(empty_dev)
    production.is_production = True
    with pytest.raises(RuleArtifactError, match="production"):
        create_rule_artifact_attestation(manifest, config=production)
    with pytest.raises(RuleArtifactError, match="production"):
        verify_rule_version_artifact(version, snapshot, config=production)

    forged = deepcopy(version)
    forged["artifact_attestation"]["status"] = "signed"
    with pytest.raises(RuleArtifactError):
        verify_rule_version_artifact(forged, snapshot, config=empty_dev)


def test_partial_or_mismatched_signing_configuration_is_rejected():
    config = _key_config()
    version, _snapshot = _version(config)
    manifest = version["artifact_attestation"]["manifest"]
    config.rule_artifact_signing_public_key_base64 = ""
    with pytest.raises(RuleArtifactError, match="incomplete"):
        create_rule_artifact_attestation(manifest, config=config)

    mismatch = _key_config()
    mismatch.rule_artifact_signing_public_key_base64 = _key_config().rule_artifact_signing_public_key_base64
    with pytest.raises(RuleArtifactError, match="match"):
        create_rule_artifact_attestation(manifest, config=mismatch)


def test_file_and_base64_key_sources_cannot_be_mixed(tmp_path):
    config = _pem_file_config(tmp_path)
    base64_config = _key_config()
    config.rule_artifact_signing_private_key_base64 = (
        base64_config.rule_artifact_signing_private_key_base64
    )
    version, _snapshot = _version(_pem_file_config(tmp_path))

    with pytest.raises(RuleArtifactError, match="multiple sources"):
        create_rule_artifact_attestation(
            version["artifact_attestation"]["manifest"],
            config=config,
        )


def test_missing_pem_key_file_is_rejected(tmp_path):
    config = _pem_file_config(tmp_path)
    config.rule_artifact_signing_private_key_file = str(tmp_path / "missing.pem")
    version, _snapshot = _version(_pem_file_config(tmp_path))

    with pytest.raises(RuleArtifactError, match="read Ed25519 private key file"):
        create_rule_artifact_attestation(
            version["artifact_attestation"]["manifest"],
            config=config,
        )
