"""Build the deterministic enterprise_v1 evaluation data artifacts.

This is a data packaging tool, not an evaluation runner.  In particular it
never executes the rule engine over real fixtures and never promotes observed
hits into labels.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any

_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_ROOT))

from app.contract_taxonomy import infer_contract_type
from eval.run_eval import _synthetic_eval_cases


SUITE_RELATIVE_DIR = Path("eval/suites/enterprise_v1")
REAL_POSITIVE_ANNOTATIONS = Path("eval/annotations/real_positive_labels.json")
TARGET_REAL_POSITIVE_RULE_IDS = {
    "R-PATTERN-ASSIGNMENT-CONSENT",
    "R-PATTERN-BROAD-ENFORCEMENT-COSTS",
    "R-PATTERN-CHANGE-OF-CONTROL",
    "R-PATTERN-CHAT-RECORD-RETENTION",
    "R-PATTERN-DEEMED-ACCEPTANCE",
    "R-PATTERN-DEPOSIT-FORFEITURE",
    "R-PATTERN-ELECTRONIC-RECORD-EVIDENCE",
    "R-PATTERN-EVIDENCE-BY-PERFORMANCE",
    "R-PATTERN-IMPROPER-BENEFIT-TRANSFER",
    "R-PATTERN-IP-LICENSE-SCOPE",
    "R-PATTERN-MAJOR-CHANGE-WRITTEN-CONFIRMATION",
    "R-PATTERN-NON-COMPETE-RESTRICTION",
    "R-PATTERN-NON-CONTRACT-PAYMENT-ACCOUNT",
    "R-PATTERN-OPEN-ENDED-SETTLEMENT",
    "R-PATTERN-REPURCHASE-VALUATION",
    "R-PATTERN-REVERSE-LICENSE",
    "R-PATTERN-SOURCE-FILE-EXCLUSION",
    "R-PATTERN-THIRD-PARTY-BENEFICIARY",
    "R-PATTERN-THIRD-PARTY-DEPENDENCY-PROOF",
    "R-PRESENCE-TERM",
}
CURATED_CONTRACT_TYPES = {
    "sample_contract.txt": "technical_service",
    "safe_contract.txt": "purchase",
    "restrictive_contract.txt": "distribution",
    "missing_core_contract.txt": "distribution",
    "payment_penalty_contract.txt": "technical_service",
}


def build_suite(root: Path) -> dict[str, bytes]:
    """Return every suite artifact as deterministic UTF-8 bytes."""
    root = root.resolve()
    curated = json.loads((root / "eval/eval_set.json").read_text(encoding="utf-8"))[
        "cases"
    ]
    regression_records = [
        *(_curated_record(root, case) for case in curated),
        *(
            _synthetic_record(case, index)
            for index, case in enumerate(_synthetic_eval_cases(), start=1)
        ),
        *_real_positive_records(root),
    ]
    regression_records.sort(key=lambda item: item["case_id"])
    smoke_records = _smoke_records(root)
    smoke_formats = _count_values(
        item["source"]["file_format"] for item in smoke_records
    )
    smoke_contract_types = _count_values(
        item["contract_type"] for item in smoke_records
    )

    cases_bytes = _jsonl_bytes(regression_records)
    smoke_bytes = _jsonl_bytes(smoke_records)
    manifest = {
        "schema_version": "contract-agent-eval-suite/v1",
        "suite_id": "enterprise_v1",
        "version": "1.1.0",
        "description": (
            "Versioned enterprise contract-review evaluation data: complete-label "
            "deterministic regression, manually reviewed partial real positives, "
            "and reference-only real-fixture smoke coverage."
        ),
        "determinism": {
            "record_order": "case_id ascending for regression; source.path ascending for smoke",
            "encoding": "UTF-8",
            "jsonl": "one compact JSON object per LF-terminated line",
        },
        "label_policies": {
            "complete": {
                "positive_field": "labels.expected_rule_ids",
                "explicit_negative_field": "labels.must_not_hit",
                "unlisted_rule_semantics": "negative",
                "metrics_allowed": True,
            },
            "partial": {
                "positive_field": "labels.expected_rule_ids",
                "explicit_negative_field": "labels.must_not_hit",
                "unlisted_rule_semantics": "unknown",
                "metrics_allowed": True,
                "purpose": "manually reviewed positive regression without inferred negatives",
            },
            "partial_unlabeled": {
                "labels": None,
                "label_status": "unlabeled",
                "unlisted_rule_semantics": "unknown",
                "metrics_allowed": False,
                "purpose": "parse/routing/performance/crash smoke only",
            },
        },
        "content_policy": {
            "curated_contracts": "project-root relative path reference only",
            "synthetic_contracts": "deterministic non-real text may be embedded",
            "real_fixtures": "path/hash/size metadata; minimal evidence excerpts live only in the annotation source",
            "observed_model_outputs_as_labels": False,
        },
        "source_inventory": {
            "curated": {
                "root": "samples",
                "count": len(curated),
                "formats": {"txt": len(curated)},
            },
            "synthetic": {
                "generator": "eval.run_eval._synthetic_eval_cases",
                "count": len(_synthetic_eval_cases()),
            },
            "manually_labeled_real_fixture": {
                "root": "tests/fixtures/contracts/real",
                "annotation_path": REAL_POSITIVE_ANNOTATIONS.as_posix(),
                "annotation_sha256": hashlib.sha256(
                    (root / REAL_POSITIVE_ANNOTATIONS).read_bytes()
                ).hexdigest(),
                "count": len(TARGET_REAL_POSITIVE_RULE_IDS),
                "label_policy": "partial",
                "derived_from_prediction": False,
            },
            "real_fixture_smoke": {
                "root": "tests/fixtures/contracts/real",
                "count": len(smoke_records),
                "formats": smoke_formats,
                "contract_types": smoke_contract_types,
            },
        },
        "splits": {
            "regression": {
                "label_policy": "complete",
                "label_policies": ["complete", "partial"],
                "count": len(regression_records),
                "curated_count": len(curated),
                "synthetic_count": len(_synthetic_eval_cases()),
                "complete_count": len(curated) + len(_synthetic_eval_cases()),
                "manually_labeled_real_count": len(TARGET_REAL_POSITIVE_RULE_IDS),
            },
            "smoke": {
                "label_policy": "partial_unlabeled",
                "label_status": "unlabeled",
                "count": len(smoke_records),
            },
        },
        "quality_gates": {
            "min_micro_recall": 1.0,
            "min_micro_precision": 1.0,
            "max_must_not_violations": 0,
            "max_failed_cases": 0,
        },
        "artifacts": {
            "regression": {
                "path": (SUITE_RELATIVE_DIR / "cases.jsonl").as_posix(),
                "format": "jsonl",
                "count": len(regression_records),
                "sha256": hashlib.sha256(cases_bytes).hexdigest(),
            },
            "smoke": {
                "path": (SUITE_RELATIVE_DIR / "smoke_manifest.jsonl").as_posix(),
                "format": "jsonl",
                "count": len(smoke_records),
                "sha256": hashlib.sha256(smoke_bytes).hexdigest(),
            },
        },
    }
    return {
        "manifest.json": _pretty_json_bytes(manifest),
        "cases.jsonl": cases_bytes,
        "smoke_manifest.jsonl": smoke_bytes,
    }


def write_suite(root: Path) -> None:
    target = root.resolve() / SUITE_RELATIVE_DIR
    target.mkdir(parents=True, exist_ok=True)
    for name, payload in build_suite(root).items():
        (target / name).write_bytes(payload)


def check_suite(root: Path) -> list[str]:
    target = root.resolve() / SUITE_RELATIVE_DIR
    drift: list[str] = []
    for name, expected in build_suite(root).items():
        path = target / name
        if not path.exists() or path.read_bytes() != expected:
            drift.append(name)
    return drift


def _curated_record(root: Path, case: dict[str, Any]) -> dict[str, Any]:
    filename = str(case["file"])
    source_path = Path("samples") / filename
    content = (root / source_path).read_bytes()
    notes = {
        key: str(case[key])
        for key in ("note", "note_must_not_hit")
        if case.get(key)
    }
    return {
        "case_id": f"ent-v1-reg-curated-{_slug(Path(filename).stem)}",
        "split": "regression",
        "label_policy": "complete",
        "contract_type": CURATED_CONTRACT_TYPES[filename],
        "review_perspective": "neutral",
        "risk_tags": _risk_tags(case["expected_rule_ids"]),
        "source": {
            "kind": "curated_fixture",
            "path": source_path.as_posix(),
            "content_sha256": hashlib.sha256(content).hexdigest(),
            "byte_size": len(content),
        },
        "input": {
            "kind": "project_path",
            "filename": filename,
            "path": source_path.as_posix(),
        },
        "labels": {
            "expected_rule_ids": list(case["expected_rule_ids"]),
            "must_not_hit": list(case["must_not_hit"]),
            "unlisted_rule_semantics": "negative",
        },
        "notes": notes,
    }


def _synthetic_record(case: dict[str, Any], index: int) -> dict[str, Any]:
    filename = str(case["file"])
    text = str(case["text"])
    scenario = re.sub(r"^synthetic_\d+_", "", Path(filename).stem)
    return {
        "case_id": f"ent-v1-reg-synthetic-{index:03d}-{_slug(scenario)}",
        "split": "regression",
        "label_policy": "complete",
        "contract_type": "technical_service",
        "review_perspective": "neutral",
        "risk_tags": _risk_tags(case["expected_rule_ids"]),
        "source": {
            "kind": "deterministic_synthetic",
            "generator": "eval.run_eval._synthetic_eval_cases",
            "generator_case_index": index,
            "scenario": scenario,
            "content_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
        },
        "input": {
            "kind": "inline_synthetic",
            "filename": filename,
            "text": text,
        },
        "labels": {
            "expected_rule_ids": list(case["expected_rule_ids"]),
            "must_not_hit": list(case["must_not_hit"]),
            "unlisted_rule_semantics": "negative",
        },
        "notes": {"purpose": "deterministic rule-regression coverage"},
    }


def _real_positive_records(root: Path) -> list[dict[str, Any]]:
    annotation_path = root / REAL_POSITIVE_ANNOTATIONS
    payload = json.loads(annotation_path.read_text(encoding="utf-8"))
    if payload.get("schema_version") != "contract-agent-real-positive-annotations/v1":
        raise ValueError("unsupported real-positive annotation schema")
    annotations = payload.get("annotations")
    if not isinstance(annotations, list):
        raise ValueError("real-positive annotations must be an array")

    rule_ids = [str(item.get("rule_id") or "") for item in annotations if isinstance(item, dict)]
    if len(rule_ids) != len(annotations) or len(rule_ids) != len(set(rule_ids)):
        raise ValueError("real-positive annotations require unique rule ids")
    if set(rule_ids) != TARGET_REAL_POSITIVE_RULE_IDS:
        missing = sorted(TARGET_REAL_POSITIVE_RULE_IDS - set(rule_ids))
        extra = sorted(set(rule_ids) - TARGET_REAL_POSITIVE_RULE_IDS)
        raise ValueError(f"real-positive rule inventory mismatch: missing={missing}, extra={extra}")

    records = [_real_positive_record(root, annotation) for annotation in annotations]
    return sorted(records, key=lambda item: item["case_id"])


def _real_positive_record(root: Path, annotation: dict[str, Any]) -> dict[str, Any]:
    rule_id = str(annotation["rule_id"])
    relative = Path(str(annotation.get("source_path") or ""))
    fixture_root = (root / "tests/fixtures/contracts/real").resolve()
    source_path = (root / relative).resolve()
    if not source_path.is_relative_to(fixture_root) or not source_path.is_file():
        raise ValueError(f"real-positive source is not a real fixture: {relative.as_posix()}")
    payload = source_path.read_bytes()
    text = source_path.read_text(encoding="utf-8")

    review = annotation.get("review")
    if not isinstance(review, dict) or review.get("decision") != "positive":
        raise ValueError(f"real-positive annotation {rule_id} requires a positive review")
    if review.get("method") != "manual_source_review" or review.get("derived_from_prediction") is not False:
        raise ValueError(f"real-positive annotation {rule_id} must be manually source-reviewed")

    evidence = annotation.get("evidence")
    if not isinstance(evidence, dict):
        raise ValueError(f"real-positive annotation {rule_id} requires evidence")
    evidence_kind = str(evidence.get("kind") or "")
    if evidence_kind == "quote":
        quote = str(evidence.get("quote") or "")
        if not quote or quote not in text:
            raise ValueError(f"real-positive evidence quote not found for {rule_id}")
        evidence_digest = hashlib.sha256(quote.encode("utf-8")).hexdigest()
        evidence_locator = str(evidence.get("locator") or "exact excerpt")
    elif evidence_kind == "absence":
        checked_terms = evidence.get("checked_terms")
        if not isinstance(checked_terms, list) or not checked_terms:
            raise ValueError(f"absence evidence requires checked_terms for {rule_id}")
        present = [str(term) for term in checked_terms if str(term) in text]
        if present:
            raise ValueError(f"absence evidence contradicted for {rule_id}: {present}")
        evidence_digest = hashlib.sha256(
            json.dumps(checked_terms, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        ).hexdigest()
        evidence_locator = "document-wide checked-term absence"
    else:
        raise ValueError(f"unsupported evidence kind for {rule_id}: {evidence_kind}")

    contract_type, _ = infer_contract_type(source_path.name, text)
    relative_posix = relative.as_posix()
    return {
        "case_id": "ent-v1-reg-real-" + _slug(rule_id),
        "split": "regression",
        "label_policy": "partial",
        "contract_type": contract_type,
        "review_perspective": "neutral",
        "risk_tags": _risk_tags([rule_id]),
        "source": {
            "kind": "manually_labeled_real_fixture",
            "path": relative_posix,
            "content_sha256": hashlib.sha256(payload).hexdigest(),
            "byte_size": len(payload),
            "annotation_path": REAL_POSITIVE_ANNOTATIONS.as_posix(),
            "annotation_id": str(annotation["annotation_id"]),
            "evidence_kind": evidence_kind,
            "evidence_locator": evidence_locator,
            "evidence_sha256": evidence_digest,
            "derived_from_prediction": False,
        },
        "input": {
            "kind": "project_path",
            "filename": source_path.name,
            "path": relative_posix,
        },
        "labels": {
            "expected_rule_ids": [rule_id],
            "must_not_hit": [],
            "unlisted_rule_semantics": "unknown",
        },
        "notes": {
            "label_basis": "manual source review",
            "annotation_scope": "target rule positive only; all unlisted rules remain unknown",
        },
    }


def _smoke_records(root: Path) -> list[dict[str, Any]]:
    fixture_root = root / "tests/fixtures/contracts/real"
    paths = sorted(
        path for path in fixture_root.rglob("*") if path.is_file()
    )
    records: list[dict[str, Any]] = []
    for path in paths:
        relative = path.relative_to(root).as_posix()
        payload = path.read_bytes()
        contract_type, _ = infer_contract_type(path.name, "")
        records.append(
            {
                "case_id": (
                    "ent-v1-smoke-"
                    + hashlib.sha256(relative.encode("utf-8")).hexdigest()[:16]
                ),
                "split": "smoke",
                "label_policy": "partial_unlabeled",
                "label_status": "unlabeled",
                "contract_type": contract_type,
                "review_perspective": "neutral",
                "risk_tags": [],
                "source": {
                    "kind": "real_fixture_reference",
                    "path": relative,
                    "file_format": path.suffix.lower().lstrip("."),
                    "byte_size": len(payload),
                    "content_sha256": hashlib.sha256(payload).hexdigest(),
                },
                "labels": None,
            }
        )
    return records


def _risk_tags(rule_ids: list[str]) -> list[str]:
    tags: set[str] = set()
    for rule_id in rule_ids:
        if rule_id.startswith("R-PRESENCE-"):
            tags.add("missing:" + rule_id.removeprefix("R-PRESENCE-").lower().replace("-", "_"))
        elif rule_id.startswith("R-PATTERN-"):
            tags.add("pattern:" + rule_id.removeprefix("R-PATTERN-").lower().replace("-", "_"))
        else:
            tags.add("rule:" + rule_id.lower().replace("-", "_"))
    return sorted(tags)


def _count_values(values: Any) -> dict[str, int]:
    counts: dict[str, int] = {}
    for value in values:
        key = str(value)
        counts[key] = counts.get(key, 0) + 1
    return {key: counts[key] for key in sorted(counts)}


def _slug(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")


def _jsonl_bytes(records: list[dict[str, Any]]) -> bytes:
    return (
        "".join(
            json.dumps(record, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
            + "\n"
            for record in records
        )
    ).encode("utf-8")


def _pretty_json_bytes(value: dict[str, Any]) -> bytes:
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode(
        "utf-8"
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="fail if generated artifacts drift")
    args = parser.parse_args()
    root = Path(__file__).resolve().parent.parent
    if args.check:
        drift = check_suite(root)
        if drift:
            print("enterprise_v1 artifact drift: " + ", ".join(drift))
            return 1
        print("enterprise_v1 artifacts are deterministic and current")
        return 0
    write_suite(root)
    print(f"wrote enterprise_v1 suite to {root / SUITE_RELATIVE_DIR}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
