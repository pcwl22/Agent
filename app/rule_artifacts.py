"""Canonical rule artifact manifests and Ed25519 attestations."""
from __future__ import annotations

import base64
import binascii
import hashlib
import json
import re
from pathlib import Path
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)

from app.config import settings


MANIFEST_SCHEMA = "contract-agent-rule-artifact/v1"
SIGNATURE_ALGORITHM = "Ed25519"
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


class RuleArtifactError(RuntimeError):
    """A rule artifact cannot be signed or trusted."""


def canonical_json_bytes(value: Any) -> bytes:
    """Serialize JSON with a stable byte representation suitable for signing."""
    try:
        payload = json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        )
    except (TypeError, ValueError) as exc:
        raise RuleArtifactError("rule artifact contains non-canonical JSON values") from exc
    return payload.encode("utf-8")


def canonical_sha256(value: Any) -> str:
    return hashlib.sha256(canonical_json_bytes(value)).hexdigest()


def build_rule_artifact_manifest(
    *,
    snapshot: dict[str, Any],
    version_id: str,
    parent_version_id: str | None,
    base_revision: int,
    iteration_id: str | None,
    evaluation_artifact_sha256: str | None,
) -> dict[str, Any]:
    """Build the complete, deterministic publication manifest."""
    normalized_version_id = _required_text(version_id, "version_id")
    if str(snapshot.get("version") or "") != normalized_version_id:
        raise RuleArtifactError("snapshot version does not match version_id")
    normalized_revision = _revision(base_revision)
    if normalized_revision < 0:
        raise RuleArtifactError("base_revision must be >= 0")
    evaluation_digest = _optional_sha256(
        evaluation_artifact_sha256,
        "evaluation_artifact_sha256",
    )
    return {
        "schema": MANIFEST_SCHEMA,
        "artifact_type": "rule_snapshot",
        "version_id": normalized_version_id,
        "snapshot_sha256": canonical_sha256(snapshot),
        "parent_version_id": _optional_text(parent_version_id),
        "base_revision": normalized_revision,
        "iteration_id": _optional_text(iteration_id),
        "evaluation_artifact_sha256": evaluation_digest,
    }


def create_rule_artifact_attestation(
    manifest: dict[str, Any],
    *,
    config: Any = settings,
) -> dict[str, Any]:
    """Sign a manifest, or create an explicit unsigned development envelope."""
    _validate_manifest_shape(manifest)
    manifest_copy = dict(manifest)
    manifest_sha256 = canonical_sha256(manifest_copy)
    key_id = _config_text(config, "rule_artifact_signing_key_id")
    private_source = _configured_key_source(config, "private")
    public_source = _configured_key_source(config, "public")
    configured = (bool(key_id), private_source is not None, public_source is not None)
    if not any(configured):
        if bool(getattr(config, "is_production", False)):
            raise RuleArtifactError("production rule promotion requires Ed25519 signing")
        return {
            "status": "unsigned",
            "algorithm": None,
            "key_id": None,
            "manifest": manifest_copy,
            "manifest_sha256": manifest_sha256,
            "signature_base64": None,
            "unsigned_reason": "development_signing_not_configured",
        }
    if not all(configured):
        raise RuleArtifactError("rule artifact signing configuration is incomplete")

    private_key = _load_private_key(private_source)
    public_key = _load_public_key(public_source)
    derived_public = private_key.public_key().public_bytes(
        serialization.Encoding.Raw,
        serialization.PublicFormat.Raw,
    )
    configured_public = public_key.public_bytes(
        serialization.Encoding.Raw,
        serialization.PublicFormat.Raw,
    )
    if derived_public != configured_public:
        raise RuleArtifactError("configured Ed25519 private/public keys do not match")
    signature = private_key.sign(canonical_json_bytes(manifest_copy))
    return {
        "status": "signed",
        "algorithm": SIGNATURE_ALGORITHM,
        "key_id": key_id,
        "manifest": manifest_copy,
        "manifest_sha256": manifest_sha256,
        "signature_base64": base64.b64encode(signature).decode("ascii"),
        "unsigned_reason": None,
    }


def verify_rule_version_artifact(
    version: dict[str, Any],
    snapshot: dict[str, Any],
    *,
    config: Any = settings,
) -> dict[str, Any]:
    """Verify envelope, manifest, signature and the exact runtime snapshot."""
    attestation = version.get("artifact_attestation")
    if not isinstance(attestation, dict):
        raise RuleArtifactError("rule version has no explicit artifact attestation")
    manifest = attestation.get("manifest")
    if not isinstance(manifest, dict):
        raise RuleArtifactError("rule artifact manifest is missing")
    _validate_manifest_shape(manifest)
    manifest_sha256 = str(attestation.get("manifest_sha256") or "").lower()
    if not _SHA256_RE.fullmatch(manifest_sha256):
        raise RuleArtifactError("rule artifact manifest digest is invalid")
    if canonical_sha256(manifest) != manifest_sha256:
        raise RuleArtifactError("rule artifact manifest digest mismatch")

    expected_manifest = build_rule_artifact_manifest(
        snapshot=snapshot,
        version_id=str(version.get("version_id") or ""),
        parent_version_id=version.get("parent_version_id"),
        base_revision=_revision(version.get("base_revision", -1)),
        iteration_id=version.get("iteration_id"),
        evaluation_artifact_sha256=version.get("evaluation_artifact_sha256"),
    )
    if canonical_json_bytes(manifest) != canonical_json_bytes(expected_manifest):
        raise RuleArtifactError("rule artifact manifest does not describe this version")
    version_snapshot = version.get("snapshot")
    if not isinstance(version_snapshot, dict):
        raise RuleArtifactError("rule version snapshot is missing")
    if canonical_json_bytes(version_snapshot) != canonical_json_bytes(snapshot):
        raise RuleArtifactError("rule version snapshot does not match runtime snapshot")

    status = str(attestation.get("status") or "")
    if status == "unsigned":
        if bool(getattr(config, "is_production", False)):
            raise RuleArtifactError("production runtime rejects unsigned rule artifacts")
        if any(
            attestation.get(field) is not None
            for field in ("algorithm", "key_id", "signature_base64")
        ):
            raise RuleArtifactError("unsigned artifact contains forged signature metadata")
        if attestation.get("unsigned_reason") != "development_signing_not_configured":
            raise RuleArtifactError("unsigned artifact reason is invalid")
        return _identity(attestation, manifest)
    if status != "signed":
        raise RuleArtifactError("rule artifact status must be signed or explicit unsigned")
    if attestation.get("algorithm") != SIGNATURE_ALGORITHM:
        raise RuleArtifactError("unsupported rule artifact signature algorithm")

    configured_key_id = _config_text(config, "rule_artifact_signing_key_id")
    public_source = _configured_key_source(config, "public")
    if not configured_key_id or public_source is None:
        raise RuleArtifactError("signed rule artifact verification configuration is incomplete")
    if str(attestation.get("key_id") or "") != configured_key_id:
        raise RuleArtifactError("rule artifact key_id is not trusted")
    signature = _decode_base64(
        str(attestation.get("signature_base64") or ""),
        expected_length=64,
        label="signature",
    )
    public_key = _load_public_key(public_source)
    try:
        public_key.verify(signature, canonical_json_bytes(manifest))
    except InvalidSignature as exc:
        raise RuleArtifactError("rule artifact signature verification failed") from exc
    return _identity(attestation, manifest)


def _identity(attestation: dict[str, Any], manifest: dict[str, Any]) -> dict[str, Any]:
    return {
        "status": str(attestation["status"]),
        "key_id": attestation.get("key_id"),
        "manifest_sha256": str(attestation["manifest_sha256"]),
        "snapshot_sha256": str(manifest["snapshot_sha256"]),
        "version_id": str(manifest["version_id"]),
    }


def _validate_manifest_shape(manifest: dict[str, Any]) -> None:
    expected_fields = {
        "schema",
        "artifact_type",
        "version_id",
        "snapshot_sha256",
        "parent_version_id",
        "base_revision",
        "iteration_id",
        "evaluation_artifact_sha256",
    }
    if set(manifest) != expected_fields:
        raise RuleArtifactError("rule artifact manifest fields are invalid")
    if manifest.get("schema") != MANIFEST_SCHEMA or manifest.get("artifact_type") != "rule_snapshot":
        raise RuleArtifactError("unsupported rule artifact manifest schema")
    _required_text(manifest.get("version_id"), "version_id")
    _required_sha256(manifest.get("snapshot_sha256"), "snapshot_sha256")
    if (
        isinstance(manifest.get("base_revision"), bool)
        or not isinstance(manifest.get("base_revision"), int)
        or manifest["base_revision"] < 0
    ):
        raise RuleArtifactError("manifest base_revision must be >= 0")
    _optional_text(manifest.get("parent_version_id"))
    _optional_text(manifest.get("iteration_id"))
    _optional_sha256(
        manifest.get("evaluation_artifact_sha256"),
        "evaluation_artifact_sha256",
    )


def _configured_key_source(config: Any, key_type: str) -> tuple[str, str] | None:
    base64_value = _config_text(
        config,
        f"rule_artifact_signing_{key_type}_key_base64",
    )
    file_value = _config_text(
        config,
        f"rule_artifact_signing_{key_type}_key_file",
    )
    if base64_value and file_value:
        raise RuleArtifactError(f"Ed25519 {key_type} key has multiple sources")
    if base64_value:
        return ("base64", base64_value)
    if file_value:
        return ("file", file_value)
    return None


def _load_private_key(source: tuple[str, str]) -> Ed25519PrivateKey:
    source_type, value = source
    if source_type == "file":
        return _load_private_key_file(value)
    raw = _decode_base64(value, expected_length=32, label="private key")
    try:
        return Ed25519PrivateKey.from_private_bytes(raw)
    except ValueError as exc:
        raise RuleArtifactError("invalid Ed25519 private key") from exc


def _load_public_key(source: tuple[str, str]) -> Ed25519PublicKey:
    source_type, value = source
    if source_type == "file":
        return _load_public_key_file(value)
    raw = _decode_base64(value, expected_length=32, label="public key")
    try:
        return Ed25519PublicKey.from_public_bytes(raw)
    except ValueError as exc:
        raise RuleArtifactError("invalid Ed25519 public key") from exc


def _load_private_key_file(value: str) -> Ed25519PrivateKey:
    data = _read_key_file(value, "private")
    try:
        key = serialization.load_pem_private_key(data, password=None)
    except (TypeError, ValueError) as exc:
        raise RuleArtifactError("invalid Ed25519 private key PEM") from exc
    if not isinstance(key, Ed25519PrivateKey):
        raise RuleArtifactError("private key PEM is not Ed25519")
    return key


def _load_public_key_file(value: str) -> Ed25519PublicKey:
    data = _read_key_file(value, "public")
    try:
        key = serialization.load_pem_public_key(data)
    except (TypeError, ValueError) as exc:
        raise RuleArtifactError("invalid Ed25519 public key PEM") from exc
    if not isinstance(key, Ed25519PublicKey):
        raise RuleArtifactError("public key PEM is not Ed25519")
    return key


def _read_key_file(value: str, key_type: str) -> bytes:
    try:
        return Path(value).expanduser().read_bytes()
    except OSError as exc:
        raise RuleArtifactError(f"unable to read Ed25519 {key_type} key file") from exc


def _decode_base64(value: str, *, expected_length: int, label: str) -> bytes:
    try:
        raw = base64.b64decode(value.encode("ascii"), validate=True)
    except (UnicodeEncodeError, binascii.Error, ValueError) as exc:
        raise RuleArtifactError(f"invalid Base64 {label}") from exc
    if len(raw) != expected_length:
        raise RuleArtifactError(f"invalid Ed25519 {label} length")
    return raw


def _required_sha256(value: Any, label: str) -> str:
    normalized = str(value or "").lower()
    if not _SHA256_RE.fullmatch(normalized):
        raise RuleArtifactError(f"{label} must be a SHA-256 hex digest")
    return normalized


def _revision(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise RuleArtifactError("base_revision must be an integer")
    return value


def _optional_sha256(value: Any, label: str) -> str | None:
    if value is None or value == "":
        return None
    return _required_sha256(value, label)


def _required_text(value: Any, label: str) -> str:
    normalized = str(value or "").strip()
    if not normalized:
        raise RuleArtifactError(f"{label} is required")
    return normalized


def _optional_text(value: Any) -> str | None:
    if value is None:
        return None
    normalized = str(value).strip()
    return normalized or None


def _config_text(config: Any, name: str) -> str:
    return str(getattr(config, name, "") or "").strip()
