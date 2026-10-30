"""Export, validate or install independently reviewed private holdout evidence.

Never creates labels or promotes a split. An operator's source/independence
attestation supplements the existing authenticated maker/checker provenance;
software cannot establish that contracts or human annotations are genuine.
"""
from __future__ import annotations

import argparse
import base64
from datetime import datetime, timezone
from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.schemas import RealSampleItem, RealSampleLabelProvenance
from app.services.real_sample_labels import real_sample_label_fingerprint
from eval.suite import SUITE_SCHEMA_VERSION, canonical_json_bytes, dataset_sha256, load_suite, quiet_evaluation_logs, suite_from_cases

MAX_SECRET_BYTES = 48 * 1024
ATTESTATION_SCHEMA = "contract-agent-private-holdout-attestation/v1"


class HoldoutError(ValueError):
    """Only non-sensitive diagnostic categories may be placed in this error."""


def _time(value: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo is None or parsed > datetime.now(timezone.utc):
            raise ValueError
        return parsed
    except (AttributeError, TypeError, ValueError):
        raise HoldoutError("Evidence timestamps must have a timezone and cannot be in the future") from None


def validate_attestation(value: dict, *, tenant_id: str, sample_ids: set[str]) -> None:
    if not isinstance(value, dict) or value.get("schema") != ATTESTATION_SCHEMA:
        raise HoldoutError("A versioned human source/independence attestation is required")
    if value.get("tenant_id") != tenant_id or not tenant_id.strip():
        raise HoldoutError("Attestation tenant mismatch")
    if value.get("real_contracts") is not True or value.get("never_used_for_tuning") is not True:
        raise HoldoutError("Real contract origin and holdout independence must be attested")
    ids = value.get("sample_ids")
    if not isinstance(ids, list) or not all(isinstance(item, str) for item in ids):
        raise HoldoutError("Attestation must identify its exact sample set")
    if len(ids) != len(set(ids)) or set(ids) != sample_ids or not sample_ids:
        raise HoldoutError("Attestation sample set is empty or mismatched")
    if not isinstance(value.get("approved_by"), str) or not value["approved_by"].strip():
        raise HoldoutError("Attestation must identify its human approver")
    _time(value.get("approved_at"))


def _validate_case(case: dict) -> None:
    if case.get("split") != "holdout" or case.get("label_policy") != "complete":
        raise HoldoutError("Every private case must be complete and explicitly assigned to holdout")
    if not isinstance(case.get("text"), str) or not case["text"].strip():
        raise HoldoutError("Holdout must contain self-contained redacted text")
    if not isinstance(case.get("source_refs"), list) or not case["source_refs"] or not all(isinstance(ref, str) and ref.strip() for ref in case["source_refs"]):
        raise HoldoutError("Traceable source references are required")
    try:
        provenance = RealSampleLabelProvenance.model_validate(case["label_provenance"])
    except (KeyError, ValueError, TypeError):
        raise HoldoutError("Invalid independent annotation/review provenance") from None
    if (provenance.policy != "complete" or provenance.status != "verified"
        or provenance.source != "manual" or provenance.derived_from_prediction is not False):
        raise HoldoutError("Only independently verified complete manual labels are eligible")
    if not provenance.labeled_by.strip() or not provenance.verified_by.strip() or provenance.labeled_by.strip() == provenance.verified_by.strip():
        raise HoldoutError("Independent maker and checker identities are required")
    if _time(provenance.verified_at) < _time(provenance.labeled_at):
        raise HoldoutError("Review cannot precede annotation")
    fingerprint = real_sample_label_fingerprint(case["text"], case.get("expected_rule_ids", []), case.get("must_not_hit", []))
    if fingerprint != provenance.label_fingerprint:
        raise HoldoutError("Annotation fingerprint mismatch")


def _text_hash(text: str) -> str:
    return hashlib.sha256("".join(text.split()).encode("utf-8")).hexdigest()


@lru_cache(maxsize=1)
def public_text_hashes() -> frozenset[str]:
    from app.parser import extract_text
    public = load_suite(ROOT / "eval/suites/enterprise_v1/manifest.json", allow_legacy=False)
    with quiet_evaluation_logs():
        return frozenset(_text_hash(case.text if case.text is not None else extract_text(case.source_path)) for case in public.cases)


def validate_payload(payload: dict) -> int:
    try:
        manifest, cases = payload["manifest"], payload["cases"]
        if not isinstance(cases, list) or not cases:
            raise HoldoutError("No eligible holdout cases; real independent annotations are still required")
        if manifest["schema_version"] != SUITE_SCHEMA_VERSION or manifest["label_policy"] != "complete":
            raise HoldoutError("Unsupported holdout manifest")
        if manifest.get("quality_gates") is not None:
            raise HoldoutError("Private holdout cannot override centrally governed quality thresholds")
        if not str(manifest["version"]).strip() or manifest["dataset_sha256"] != dataset_sha256(cases):
            raise HoldoutError("Holdout version or dataset hash is invalid")
        ids = {case["case_id"] for case in cases}
        if len(ids) != len(cases):
            raise HoldoutError("Duplicate holdout case identities")
        validate_attestation(manifest["holdout_attestation"], tenant_id=manifest["tenant_id"], sample_ids=ids)
        seen = set()
        for case in cases:
            _validate_case(case)
            if _time(manifest["holdout_attestation"]["approved_at"]) < _time(case["label_provenance"]["verified_at"]):
                raise HoldoutError("Source attestation cannot precede label verification")
            digest = _text_hash(case["text"])
            if digest in seen:
                raise HoldoutError("Duplicate holdout contract text")
            seen.add(digest)
        suite_from_cases(cases, suite_id=manifest["suite_id"], samples_root=ROOT, private=True)
        if public_text_hashes() & seen:
            raise HoldoutError("Holdout overlaps the public benchmark")
        return len(cases)
    except HoldoutError:
        raise
    except (KeyError, TypeError, ValueError, OSError, AttributeError):
        # Pydantic/evaluation exceptions may contain text or labels; never print them.
        raise HoldoutError("Invalid private holdout evidence") from None


def export_payload(samples: list[dict], *, attestation: dict, tenant_id: str, suite_id: str, version: str) -> dict:
    selected = [sample for sample in samples if sample.get("split") == "holdout"]
    cases = []
    for raw in selected:
        try:
            sample = RealSampleItem.model_validate(raw)
        except ValueError:
            raise HoldoutError("Invalid stored holdout provenance") from None
        cases.append({
            "case_id": sample.sample_id, "text": sample.redacted_text,
            "expected_rule_ids": sample.expected_rule_ids, "must_not_hit": sample.must_not_hit,
            "perspective": sample.review_perspective.value, "contract_type": "auto",
            "split": sample.split, "label_policy": sample.label_provenance.policy,
            "source_refs": sample.source_refs, "label_provenance": sample.label_provenance.model_dump(),
        })
    payload = {"manifest": {
        "schema_version": SUITE_SCHEMA_VERSION, "suite_id": suite_id, "version": version,
        "label_policy": "complete", "dataset_sha256": dataset_sha256(cases),
        "tenant_id": tenant_id, "holdout_attestation": attestation,
    }, "cases": cases}
    validate_payload(payload)
    return payload


def secret_bytes(payload: dict) -> bytes:
    validate_payload(payload)
    encoded = base64.b64encode(canonical_json_bytes(payload))
    if len(encoded) > MAX_SECRET_BYTES:
        raise HoldoutError("Holdout exceeds GitHub's 48 KiB secret limit; use governed private artifact storage")
    return encoded


def write_private(path: Path, payload: dict) -> None:
    secret_bytes(payload)
    # Require an ignored location, and reject tracked files even if ignore rules change.
    resolved = path.resolve()
    if resolved.is_relative_to(ROOT):
        tracked = subprocess.run(["git", "ls-files", "--error-unmatch", "--", str(resolved)], cwd=ROOT, capture_output=True)
        ignored = subprocess.run(["git", "check-ignore", "--quiet", "--", str(resolved)], cwd=ROOT)
        if tracked.returncode == 0 or ignored.returncode != 0:
            raise HoldoutError("Private output must be outside the repository or in an ignored directory")
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "wb") as stream:
        stream.write(canonical_json_bytes(payload))


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    export = sub.add_parser("export")
    for name in ("tenant-id", "suite-id", "version", "attestation", "output"):
        export.add_argument("--" + name, required=True)
    validate = sub.add_parser("validate")
    validate.add_argument("--input", type=Path, required=True)
    upload = sub.add_parser("upload")
    upload.add_argument("--input", type=Path, required=True)
    upload.add_argument("--repo", required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == "export":
            from app.config import settings
            from app.postgres_store import PostgresStore
            store = PostgresStore(settings.database_url, tenant_id=args.tenant_id)
            try:
                samples = store.views.samples.list_real_samples(include_holdout=True)
            finally:
                store.close()
            payload = export_payload(samples, attestation=json.loads(Path(args.attestation).read_bytes()),
                                     tenant_id=args.tenant_id, suite_id=args.suite_id, version=args.version)
            write_private(Path(args.output), payload)
        else:
            payload = json.loads(args.input.read_bytes())
        encoded = secret_bytes(payload)
        if args.command == "upload":
            result = subprocess.run(["gh", "secret", "set", "PRIVATE_HOLDOUT_B64", "--repo", args.repo], input=encoded, capture_output=True)
            if result.returncode:
                raise HoldoutError("GitHub secret installation failed; inspect authentication and repository access")
        print(f"Private holdout {args.command}: {len(payload['cases'])} verified cases, {len(encoded)} encoded bytes")
        return 0
    except HoldoutError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except Exception:
        print("Private holdout operation failed; inspect local configuration and access", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
