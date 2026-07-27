"""Versioned, reproducible offline evaluation suites."""
from __future__ import annotations

import hashlib
import json
import logging
import platform
import sys
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path
from time import perf_counter
from typing import Any, Callable, Iterable


SUITE_SCHEMA_VERSION = "contract-agent-eval-suite/v1"
REPORT_SCHEMA_VERSION = "contract-agent-eval-report/v1"
LABEL_POLICIES = frozenset({"complete", "partial", "unlabeled"})
PERSPECTIVES = frozenset({"neutral", "party_a", "party_b"})
EVALUATION_MODES = frozenset({"development", "release", "production"})
DEFAULT_QUALITY_GATES: dict[str, float | int] = {
    "min_micro_recall": 1.0,
    "min_micro_precision": 1.0,
    "max_must_not_violations": 0,
    "max_failed_cases": 0,
    "max_smoke_failures": 0,
}
_GATE_KEYS = frozenset(
    {
        "min_micro_recall",
        "min_micro_precision",
        "min_macro_recall",
        "min_macro_precision",
        "max_must_not_violations",
        "max_failed_cases",
        "max_complete_unexpected",
        "max_review_queue",
        "max_smoke_failures",
    }
)


class SuiteValidationError(ValueError):
    """A suite manifest or case is invalid or has lost integrity."""


class SuiteExecutionError(RuntimeError):
    """A case could not be evaluated."""


@dataclass(frozen=True, slots=True)
class EvalCase:
    suite_id: str
    case_id: str
    file_name: str
    text: str | None
    source_path: Path | None
    expected_rule_ids: tuple[str, ...]
    must_not_hit: tuple[str, ...]
    label_policy: str
    contract_type: str
    perspective: str
    risk_tags: tuple[str, ...]
    split: str
    source_sha256: str | None = None
    source_byte_size: int | None = None
    private: bool = False


@dataclass(frozen=True, slots=True)
class EvalSuite:
    path: Path
    manifest: dict[str, Any]
    cases: tuple[EvalCase, ...]
    dataset_sha256: str
    quality_gates: dict[str, float | int]
    private: bool = False
    legacy: bool = False

    @property
    def suite_id(self) -> str:
        return str(self.manifest["suite_id"])


def canonical_json_bytes(value: Any) -> bytes:
    try:
        return json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise SuiteValidationError("suite contains non-canonical JSON values") from exc


@contextmanager
def quiet_evaluation_logs(*, enabled: bool = True):
    """Keep machine evaluation output concise without changing app-wide config."""
    if not enabled:
        yield
        return
    loggers = [logging.getLogger(name) for name in ("app.parser", "app.rule_engine")]
    previous = [logger.level for logger in loggers]
    try:
        for logger in loggers:
            logger.setLevel(logging.WARNING)
        yield
    finally:
        for logger, level in zip(loggers, previous, strict=True):
            logger.setLevel(level)


def dataset_sha256(cases: list[dict[str, Any]]) -> str:
    return hashlib.sha256(canonical_json_bytes(cases)).hexdigest()


def load_suite(
    path: str | Path,
    *,
    private: bool = False,
    allow_legacy: bool = True,
) -> EvalSuite:
    suite_path = Path(path).resolve()
    try:
        payload = json.loads(suite_path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise SuiteValidationError(f"cannot read suite: {suite_path}") from exc
    except json.JSONDecodeError as exc:
        raise SuiteValidationError(f"suite is not valid JSON: {suite_path}") from exc
    if isinstance(payload, dict) and "artifacts" in payload and "cases" not in payload:
        return _load_artifact_manifest(suite_path, payload, private=private)
    if not isinstance(payload, dict) or not isinstance(payload.get("cases"), list):
        raise SuiteValidationError("suite must contain a cases array")
    raw_cases = payload["cases"]
    computed_sha256 = dataset_sha256(raw_cases)
    raw_manifest = payload.get("manifest")
    legacy = raw_manifest is None
    if legacy:
        if not allow_legacy:
            raise SuiteValidationError("versioned suite manifest is required")
        manifest = {
            "schema_version": "legacy/unversioned",
            "suite_id": f"legacy-{suite_path.stem}",
            "version": "unversioned",
            "label_policy": "complete",
            "dataset_sha256": computed_sha256,
            "samples_root": str(_legacy_samples_root(suite_path)),
            "quality_gates": dict(DEFAULT_QUALITY_GATES),
        }
    else:
        manifest = _validate_manifest(raw_manifest, computed_sha256)

    samples_root = _samples_root(suite_path, manifest, legacy=legacy)
    cases = _normalize_cases(
        raw_cases,
        suite_id=str(manifest["suite_id"]),
        default_policy=str(manifest["label_policy"]),
        samples_root=samples_root,
        private=private,
    )
    return EvalSuite(
        path=suite_path,
        manifest=manifest,
        cases=tuple(cases),
        dataset_sha256=computed_sha256,
        quality_gates=_normalize_quality_gates(manifest.get("quality_gates")),
        private=private,
        legacy=legacy,
    )


def suite_from_cases(
    raw_cases: list[dict[str, Any]],
    *,
    suite_id: str = "adhoc",
    samples_root: str | Path,
    label_policy: str = "complete",
    private: bool = False,
) -> EvalSuite:
    """Build an in-memory suite for compatibility adapters and tests."""
    policy = _label_policy(label_policy)
    digest = dataset_sha256(raw_cases)
    manifest = {
        "schema_version": SUITE_SCHEMA_VERSION,
        "suite_id": _non_empty_text(suite_id, "suite_id"),
        "version": "adhoc",
        "label_policy": policy,
        "dataset_sha256": digest,
        "quality_gates": dict(DEFAULT_QUALITY_GATES),
    }
    cases = _normalize_cases(
        raw_cases,
        suite_id=suite_id,
        default_policy=policy,
        samples_root=Path(samples_root).resolve(),
        private=private,
    )
    return EvalSuite(
        path=Path("<memory>"),
        manifest=manifest,
        cases=tuple(cases),
        dataset_sha256=digest,
        quality_gates=dict(DEFAULT_QUALITY_GATES),
        private=private,
    )


def extend_suite(suite: EvalSuite, raw_cases: list[dict[str, Any]]) -> EvalSuite:
    """Append deterministic built-ins to a legacy suite without changing its file."""
    samples_root = _samples_root(suite.path, suite.manifest, legacy=suite.legacy)
    appended = _normalize_cases(
        raw_cases,
        suite_id=suite.suite_id,
        default_policy=str(suite.manifest["label_policy"]),
        samples_root=samples_root,
        private=suite.private,
    )
    existing_ids = {case.case_id for case in suite.cases}
    overlap = existing_ids & {case.case_id for case in appended}
    if overlap:
        raise SuiteValidationError(f"duplicate case id: {sorted(overlap)[0]}")
    combined = suite.cases + tuple(appended)
    effective_digest = _normalized_cases_sha256(combined)
    manifest = dict(suite.manifest)
    manifest["dataset_sha256"] = effective_digest
    manifest["synthetic_extension"] = "builtin-v1"
    return replace(
        suite,
        manifest=manifest,
        cases=combined,
        dataset_sha256=effective_digest,
    )


def evaluate_suites(
    suites: Iterable[EvalSuite],
    *,
    hit_resolver: Callable[[EvalCase], Any] | None = None,
    mode: str = "development",
) -> dict[str, Any]:
    suite_list = list(suites)
    if not suite_list:
        raise SuiteValidationError("at least one suite is required")
    normalized_mode = validate_evaluation_mode(suite_list, mode=mode)
    resolver = hit_resolver or RuleEngineHitResolver()
    case_results: list[dict[str, Any]] = []
    public_case_results: list[dict[str, Any]] = []
    smoke_results: list[dict[str, Any]] = []
    review_queue: list[dict[str, str]] = []
    public_review_queue: list[dict[str, str]] = []
    suite_reports: list[dict[str, Any]] = []
    gate_failures: list[dict[str, Any]] = []
    sources = {
        "public_labeled_cases": 0,
        "private_labeled_cases": 0,
        "public_smoke_cases": 0,
        "private_smoke_cases": 0,
    }

    for suite in suite_list:
        suite_case_results: list[dict[str, Any]] = []
        suite_smoke_results: list[dict[str, Any]] = []
        for case in suite.cases:
            started = perf_counter()
            try:
                observation = _normalize_observation(resolver(case), case)
            except Exception as exc:  # noqa: BLE001
                if case.label_policy == "unlabeled":
                    smoke_result = _smoke_failure(case, exc, perf_counter() - started)
                    suite_smoke_results.append(smoke_result)
                    smoke_results.append(smoke_result)
                    sources[
                        "private_smoke_cases" if case.private else "public_smoke_cases"
                    ] += 1
                    continue
                if isinstance(exc, SuiteExecutionError):
                    raise
                raise SuiteExecutionError(
                    f"case {suite.suite_id}/{case.case_id} execution failed"
                ) from exc
            if case.label_policy == "unlabeled":
                smoke_result = _smoke_success(
                    case,
                    observation,
                    perf_counter() - started,
                )
                suite_smoke_results.append(smoke_result)
                smoke_results.append(smoke_result)
                sources[
                    "private_smoke_cases" if case.private else "public_smoke_cases"
                ] += 1
                continue
            result, queued = _evaluate_case(case, observation)
            suite_case_results.append(result)
            case_results.append(result)
            review_queue.extend(queued)
            sources[
                "private_labeled_cases" if case.private else "public_labeled_cases"
            ] += 1
            if not case.private:
                public_case_results.append(result)
                public_review_queue.extend(queued)

        metrics = _aggregate_metrics(suite_case_results)
        smoke = _aggregate_smoke(suite_smoke_results)
        metrics["smoke_failed_cases"] = smoke["failed_cases"]
        gate = evaluate_quality_gate(metrics, suite.quality_gates)
        aggregate_suite_report = {
            "private": suite.private,
            "case_count": len(suite_case_results) + len(suite_smoke_results),
            "labeled_case_count": len(suite_case_results),
            "smoke_case_count": len(suite_smoke_results),
            "metrics": metrics,
            "smoke": smoke,
        }
        if suite.private:
            suite_report = {
                **aggregate_suite_report,
                "gate": {
                    "passed": gate["passed"],
                    "failure_count": len(gate["failures"]),
                },
            }
        else:
            suite_report = {
                "suite_id": suite.suite_id,
                "version": str(suite.manifest["version"]),
                "schema_version": str(suite.manifest["schema_version"]),
                "dataset_sha256": suite.dataset_sha256,
                "label_policy": str(suite.manifest["label_policy"]),
                "legacy": suite.legacy,
                **aggregate_suite_report,
                "quality_gates": suite.quality_gates,
                "gate": gate,
            }
            if isinstance(suite.manifest.get("artifacts"), dict):
                suite_report["artifacts"] = suite.manifest["artifacts"]
        suite_reports.append(suite_report)
        if suite.private and gate["failures"]:
            gate_failures.append(
                {
                    "suite_id": "private-holdout",
                    "gate": "aggregate_private_quality_gate",
                    "actual": len(gate["failures"]),
                    "operator": "==",
                    "threshold": 0,
                }
            )
        elif not suite.private:
            gate_failures.extend(
                {"suite_id": suite.suite_id, **failure}
                for failure in gate["failures"]
            )

    aggregate_metrics = _aggregate_metrics(case_results)
    aggregate_smoke = _aggregate_smoke(smoke_results)
    aggregate_metrics["smoke_failed_cases"] = aggregate_smoke["failed_cases"]
    rule_slices = _build_rule_slices(public_case_results)
    rule_coverage = _build_rule_coverage(
        rule_slices,
        _resolver_rule_ids(resolver),
        _resolver_example_rule_ids(resolver),
    )
    release_gate_enforced = normalized_mode in {"release", "production"}
    rule_coverage["release_gate_enforced"] = release_gate_enforced
    unprotected_rules = rule_coverage["unprotected_rules"]
    if release_gate_enforced and unprotected_rules:
        gate_failures.append(
            {
                "gate": "max_unprotected_rules",
                "operator": "<=",
                "threshold": 0,
                "actual": len(unprotected_rules),
                "rule_ids": unprotected_rules,
            }
        )
    return {
        "report_schema_version": REPORT_SCHEMA_VERSION,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "mode": normalized_mode,
        "suites": suite_reports,
        "sources": sources,
        "metrics": aggregate_metrics,
        "smoke": aggregate_smoke,
        "slices": _build_slices(public_case_results),
        "rule_slices": rule_slices,
        "rule_coverage": rule_coverage,
        "cases": public_case_results,
        "review_queue": public_review_queue,
        "private_review_queue_count": len(review_queue) - len(public_review_queue),
        "ruleset_identity": _resolver_identity(resolver),
        "environment": {
            "python": platform.python_version(),
            "implementation": platform.python_implementation(),
            "platform": platform.platform(),
            "executable": Path(sys.executable).name,
        },
        "gate": {"passed": not gate_failures, "failures": gate_failures},
    }


def validate_evaluation_mode(
    suites: Iterable[EvalSuite],
    *,
    mode: str,
) -> str:
    normalized = str(mode or "").strip().lower()
    if normalized not in EVALUATION_MODES:
        raise SuiteValidationError(
            "evaluation mode must be development, release, or production"
        )
    if normalized == "development":
        return normalized
    private_suites = [suite for suite in suites if suite.private]
    if not private_suites:
        raise SuiteValidationError(
            f"{normalized} mode requires at least one private holdout suite"
        )
    complete_cases = sum(
        case.label_policy == "complete"
        for suite in private_suites
        for case in suite.cases
    )
    if complete_cases == 0:
        raise SuiteValidationError(
            f"{normalized} mode requires at least one complete-label private holdout case"
        )
    return normalized


def evaluate_quality_gate(
    metrics: dict[str, Any],
    policy: dict[str, float | int],
) -> dict[str, Any]:
    checks = {
        "min_micro_recall": (metrics["micro_recall"], ">="),
        "min_micro_precision": (metrics["micro_precision"], ">="),
        "min_macro_recall": (metrics["macro_recall"], ">="),
        "min_macro_precision": (metrics["macro_precision"], ">="),
        "max_must_not_violations": (metrics["must_not_violations"], "<="),
        "max_failed_cases": (metrics["failed_cases"], "<="),
        "max_complete_unexpected": (metrics["complete_unexpected"], "<="),
        "max_review_queue": (metrics["review_queue"], "<="),
        "max_smoke_failures": (metrics["smoke_failed_cases"], "<="),
    }
    failures: list[dict[str, Any]] = []
    for name, threshold in policy.items():
        actual, operator = checks[name]
        passed = actual >= threshold if operator == ">=" else actual <= threshold
        if not passed:
            failures.append(
                {
                    "gate": name,
                    "operator": operator,
                    "threshold": threshold,
                    "actual": actual,
                }
            )
    return {"passed": not failures, "failures": failures}


class RuleEngineHitResolver:
    """Execute a case against the deterministic production RuleEngine."""

    def __init__(self, rules_path: str | Path | None = None) -> None:
        from app.rule_engine import RuleEngine

        root = Path(__file__).resolve().parent.parent
        self.engine = RuleEngine(rules_path or root / "rules" / "general_commercial")

    def __call__(self, case: EvalCase) -> dict[str, Any]:
        from app.contract_taxonomy import infer_contract_type
        from app.parser import extract_text, split_clauses

        if case.text is not None:
            full_text = case.text
            payload = full_text.encode("utf-8")
        elif case.source_path is not None:
            try:
                payload = case.source_path.read_bytes()
            except OSError as exc:
                raise SuiteExecutionError(f"case {case.case_id} source cannot be read") from exc
            full_text = extract_text(case.source_path)
        else:  # guarded by validation
            raise SuiteExecutionError(f"case {case.case_id} has no input")
        if case.source_byte_size is not None and len(payload) != case.source_byte_size:
            raise SuiteExecutionError(f"case {case.case_id} source byte_size mismatch")
        if (
            case.source_sha256 is not None
            and hashlib.sha256(payload).hexdigest() != case.source_sha256
        ):
            raise SuiteExecutionError(f"case {case.case_id} source SHA-256 mismatch")
        contract_type = case.contract_type
        if contract_type in {"", "auto"}:
            contract_type, _label = infer_contract_type(case.file_name, full_text)
        findings = self.engine.run(
            full_text,
            split_clauses(full_text),
            contract_type=contract_type,
            review_perspective=case.perspective,
        )
        hits = {
            finding.evidence.rule_id
            for finding in findings
            if finding.evidence.rule_id
        }
        return {"hit_rule_ids": hits, "contract_type": contract_type}

    def identity(self) -> dict[str, Any]:
        from app.rule_version_store import serializable_rule

        rules = [serializable_rule(rule) for rule in self.engine.rules]
        return {
            "resolver": type(self).__name__,
            "rules_path": _logical_project_path(self.engine.rules_path),
            "ruleset_version": self.engine.version or "unversioned",
            "contract_type": self.engine.contract_type or "general_commercial",
            "rule_count": len(rules),
            "rules_sha256": hashlib.sha256(canonical_json_bytes(rules)).hexdigest(),
        }

    def rule_ids(self) -> list[str]:
        """Expose ruleset ids so reports can list zero-positive (unprotected) rules."""
        return [str(rule.get("id")) for rule in self.engine.rules if rule.get("id")]

    def example_rule_ids(self) -> list[str]:
        """Rules that carry inline `examples.match` micro-regressions (pytest-side net)."""
        return [
            str(rule.get("id"))
            for rule in self.engine.rules
            if rule.get("id") and (rule.get("examples") or {}).get("match")
        ]


def _load_artifact_manifest(
    manifest_path: Path,
    raw_manifest: dict[str, Any],
    *,
    private: bool,
) -> EvalSuite:
    """Load labeled regression and reference-only smoke artifacts."""
    suite_id = _non_empty_text(raw_manifest.get("suite_id"), "suite_id")
    schema_version = _non_empty_text(raw_manifest.get("schema_version"), "schema_version")
    artifacts = raw_manifest.get("artifacts")
    if not isinstance(artifacts, dict) or "regression" not in artifacts:
        raise SuiteValidationError("enterprise manifest requires a regression artifact")
    regression_cases, regression_digest, regression_artifact = _load_jsonl_artifact(
        artifacts,
        "regression",
    )
    smoke_cases: list[dict[str, Any]] = []
    normalized_artifacts = {"regression": regression_artifact}
    artifact_digests = {"regression": regression_digest}
    if "smoke" in artifacts:
        smoke_cases, smoke_digest, smoke_artifact = _load_jsonl_artifact(
            artifacts,
            "smoke",
        )
        normalized_artifacts["smoke"] = smoke_artifact
        artifact_digests["smoke"] = smoke_digest
    split_manifest = raw_manifest.get("splits")
    regression_split = (
        split_manifest.get("regression")
        if isinstance(split_manifest, dict)
        else None
    )
    default_policy = (
        str(regression_split.get("label_policy"))
        if isinstance(regression_split, dict)
        else "complete"
    )
    default_policy = _label_policy(default_policy)
    quality_gates = _normalize_quality_gates(raw_manifest.get("quality_gates"))
    digest = hashlib.sha256(canonical_json_bytes(artifact_digests)).hexdigest()
    manifest = {
        "schema_version": schema_version,
        "suite_id": suite_id,
        "version": str(raw_manifest.get("version") or schema_version),
        "label_policy": default_policy,
        "dataset_sha256": digest,
        "quality_gates": quality_gates,
        "artifacts": normalized_artifacts,
    }
    cases = _normalize_cases(
        regression_cases + smoke_cases,
        suite_id=suite_id,
        default_policy=default_policy,
        samples_root=_project_root(),
        private=private,
    )
    return EvalSuite(
        path=manifest_path,
        manifest=manifest,
        cases=tuple(cases),
        dataset_sha256=digest,
        quality_gates=quality_gates,
        private=private,
        legacy=False,
    )


def _load_jsonl_artifact(
    artifacts: dict[str, Any],
    name: str,
) -> tuple[list[dict[str, Any]], str, dict[str, Any]]:
    artifact = artifacts.get(name)
    if not isinstance(artifact, dict):
        raise SuiteValidationError(f"{name} artifact must be an object")
    if artifact.get("format") != "jsonl":
        raise SuiteValidationError(f"{name} artifact format must be jsonl")
    relative_path = _non_empty_text(artifact.get("path"), f"artifacts.{name}.path")
    artifact_path = (_project_root() / relative_path).resolve()
    if not artifact_path.is_relative_to(_project_root()):
        raise SuiteValidationError(f"{name} artifact escapes project root")
    try:
        payload = artifact_path.read_bytes()
    except OSError as exc:
        raise SuiteValidationError(f"{name} artifact cannot be read") from exc
    digest = hashlib.sha256(payload).hexdigest()
    declared_digest = str(artifact.get("sha256") or "").lower()
    if digest != declared_digest:
        raise SuiteValidationError(
            f"dataset_sha256 mismatch: declared {declared_digest or 'missing'}, computed {digest}"
        )
    raw_cases = _read_jsonl(payload, artifact_path)
    count = artifact.get("count")
    if isinstance(count, bool) or not isinstance(count, int) or count != len(raw_cases):
        raise SuiteValidationError(f"{name} artifact count mismatch")
    return raw_cases, digest, {
        "count": count,
        "format": "jsonl",
        "path": relative_path,
        "sha256": digest,
    }


def _read_jsonl(payload: bytes, path: Path) -> list[dict[str, Any]]:
    try:
        text = payload.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise SuiteValidationError(f"JSONL artifact is not UTF-8: {path}") from exc
    cases: list[dict[str, Any]] = []
    for line_number, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            continue
        try:
            value = json.loads(line)
        except json.JSONDecodeError as exc:
            raise SuiteValidationError(
                f"invalid JSONL record at {path}:{line_number}"
            ) from exc
        if not isinstance(value, dict):
            raise SuiteValidationError(
                f"JSONL record at {path}:{line_number} must be an object"
            )
        cases.append(value)
    return cases


def _validate_manifest(value: Any, computed_sha256: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise SuiteValidationError("manifest must be an object")
    required = {
        "schema_version",
        "suite_id",
        "version",
        "label_policy",
        "dataset_sha256",
    }
    missing = required - set(value)
    if missing:
        raise SuiteValidationError(f"manifest is missing field: {sorted(missing)[0]}")
    if value["schema_version"] != SUITE_SCHEMA_VERSION:
        raise SuiteValidationError("unsupported suite schema_version")
    manifest = dict(value)
    _non_empty_text(manifest["suite_id"], "suite_id")
    _non_empty_text(manifest["version"], "version")
    _label_policy(manifest["label_policy"])
    declared = str(manifest["dataset_sha256"] or "").lower()
    if declared != computed_sha256:
        raise SuiteValidationError(
            f"dataset_sha256 mismatch: declared {declared or 'missing'}, computed {computed_sha256}"
        )
    if "samples_root" in manifest and not isinstance(manifest["samples_root"], str):
        raise SuiteValidationError("samples_root must be a string")
    _normalize_quality_gates(manifest.get("quality_gates"))
    return manifest


def _normalize_cases(
    raw_cases: list[Any],
    *,
    suite_id: str,
    default_policy: str,
    samples_root: Path,
    private: bool,
) -> list[EvalCase]:
    cases: list[EvalCase] = []
    seen: set[str] = set()
    for index, raw in enumerate(raw_cases):
        if not isinstance(raw, dict):
            raise SuiteValidationError(f"case at index {index} must be an object")
        case_id = str(raw.get("case_id") or raw.get("id") or raw.get("file") or "").strip()
        if not case_id:
            raise SuiteValidationError(f"case at index {index} requires id or file")
        if case_id in seen:
            raise SuiteValidationError(f"duplicate case id: {case_id}")
        seen.add(case_id)
        input_payload = raw.get("input") if isinstance(raw.get("input"), dict) else {}
        source_payload = raw.get("source") if isinstance(raw.get("source"), dict) else {}
        text = raw.get("text", input_payload.get("text"))
        if text is not None and not isinstance(text, str):
            raise SuiteValidationError(f"case {case_id} text must be a string")
        file_value = str(
            raw.get("file")
            or input_payload.get("path")
            or source_payload.get("path")
            or ""
        ).strip()
        file_name = str(input_payload.get("filename") or Path(file_value).name or case_id)
        if text is None and not file_value:
            raise SuiteValidationError(f"case {case_id} requires text or file")
        source_path = None
        if text is None:
            source_path = (samples_root / file_value).resolve()
            if not source_path.is_relative_to(samples_root):
                raise SuiteValidationError(f"case {case_id} file escapes samples_root")
        labels = raw.get("labels") if isinstance(raw.get("labels"), dict) else {}
        expected = _rule_ids(
            raw.get("expected_rule_ids", labels.get("expected_rule_ids", [])),
            case_id,
            "expected_rule_ids",
        )
        must_not = _rule_ids(
            raw.get("must_not_hit", labels.get("must_not_hit", [])),
            case_id,
            "must_not_hit",
        )
        overlap = set(expected) & set(must_not)
        if overlap:
            raise SuiteValidationError(
                f"case {case_id} labels overlap: {sorted(overlap)[0]}"
            )
        policy = _label_policy(raw.get("label_policy", default_policy))
        if policy == "unlabeled":
            if expected or must_not:
                raise SuiteValidationError(
                    f"case {case_id} unlabeled smoke cannot contain labels"
                )
            if raw.get("labels", None) is not None:
                raise SuiteValidationError(
                    f"case {case_id} unlabeled smoke labels must be null"
                )
        elif policy == "complete" and isinstance(raw.get("labels"), dict):
            semantics = raw["labels"].get("unlisted_rule_semantics")
            if semantics not in (None, "negative"):
                raise SuiteValidationError(
                    f"case {case_id} complete labels require negative unlisted semantics"
                )
        perspective = str(raw.get("perspective") or raw.get("review_perspective") or "neutral")
        if perspective not in PERSPECTIVES:
            raise SuiteValidationError(f"case {case_id} has invalid perspective")
        contract_type = str(raw.get("contract_type") or "auto").strip() or "auto"
        raw_risk = raw.get("risk_tags", raw.get("risk", raw.get("risk_level", "unspecified")))
        if isinstance(raw_risk, list):
            risk_tags = tuple(sorted({str(item).strip() for item in raw_risk if str(item).strip()}))
        else:
            risk_value = str(raw_risk or "unspecified").strip()
            risk_tags = (risk_value,) if risk_value else ()
        split = str(raw.get("split") or "test").strip()
        if not risk_tags:
            risk_tags = ("unspecified",)
        if not split:
            raise SuiteValidationError(f"case {case_id} risk and split must be non-empty")
        source_sha256 = str(source_payload.get("content_sha256") or "").lower() or None
        if source_sha256 is not None and (
            len(source_sha256) != 64
            or any(character not in "0123456789abcdef" for character in source_sha256)
        ):
            raise SuiteValidationError(f"case {case_id} source SHA-256 is invalid")
        source_byte_size = source_payload.get("byte_size")
        if source_byte_size is not None and (
            isinstance(source_byte_size, bool)
            or not isinstance(source_byte_size, int)
            or source_byte_size < 0
        ):
            raise SuiteValidationError(f"case {case_id} source byte_size is invalid")
        cases.append(
            EvalCase(
                suite_id=suite_id,
                case_id=case_id,
                file_name=file_name,
                text=text,
                source_path=source_path,
                expected_rule_ids=tuple(expected),
                must_not_hit=tuple(must_not),
                label_policy=policy,
                contract_type=contract_type,
                perspective=perspective,
                risk_tags=risk_tags,
                split=split,
                source_sha256=source_sha256,
                source_byte_size=source_byte_size,
                private=private,
            )
        )
    return cases


def _normalize_observation(value: Any, case: EvalCase) -> dict[str, Any]:
    if isinstance(value, dict):
        raw_hits = value.get("hit_rule_ids", value.get("hits", []))
        contract_type = str(value.get("contract_type") or case.contract_type)
    else:
        raw_hits = value
        contract_type = case.contract_type
    if isinstance(raw_hits, str) or not isinstance(raw_hits, (set, list, tuple, frozenset)):
        raise SuiteExecutionError(f"case {case.case_id} resolver must return rule ids")
    hits = sorted({str(item).strip() for item in raw_hits if str(item).strip()})
    return {"hits": hits, "contract_type": contract_type or "auto"}


def _evaluate_case(
    case: EvalCase,
    observation: dict[str, Any],
) -> tuple[dict[str, Any], list[dict[str, str]]]:
    hits = set(observation["hits"])
    expected = set(case.expected_rule_ids)
    must_not = set(case.must_not_hit)
    matched = expected & hits
    missed = expected - hits
    violations = must_not & hits
    unexpected = hits - expected - must_not
    false_positives = set(violations)
    if case.label_policy == "complete":
        false_positives.update(unexpected)
    tp = len(matched)
    fn = len(missed)
    fp = len(false_positives)
    recall = tp / (tp + fn) if tp + fn else 1.0
    precision = tp / (tp + fp) if tp + fp else 1.0
    passed = not missed and not violations and (
        case.label_policy == "partial" or not unexpected
    )
    queued = [
        {
            "suite_id": case.suite_id,
            "case_id": case.case_id,
            "rule_id": rule_id,
            "reason": "partial_label_unexpected_hit",
        }
        for rule_id in sorted(unexpected)
        if case.label_policy == "partial"
    ]
    return (
        {
            "suite_id": case.suite_id,
            "case_id": case.case_id,
            "file": case.file_name,
            "private": case.private,
            "label_policy": case.label_policy,
            "contract_type": observation["contract_type"],
            "perspective": case.perspective,
            "risk": list(case.risk_tags),
            "split": case.split,
            "hits": sorted(hits),
            "matched": sorted(matched),
            "missed": sorted(missed),
            "violations": sorted(violations),
            "unexpected": sorted(unexpected),
            "recall": recall,
            "precision": precision,
            "passed": passed,
            "tp": tp,
            "fp": fp,
            "fn": fn,
        },
        queued,
    )


def _smoke_success(
    case: EvalCase,
    observation: dict[str, Any],
    elapsed_seconds: float,
) -> dict[str, Any]:
    return {
        "suite_id": case.suite_id,
        "private": case.private,
        "contract_type": observation["contract_type"],
        "passed": True,
        "duration_ms": elapsed_seconds * 1000,
        "observed_hit_count": len(observation["hits"]),
        "error_type": None,
    }


def _smoke_failure(
    case: EvalCase,
    error: Exception,
    elapsed_seconds: float,
) -> dict[str, Any]:
    return {
        "suite_id": case.suite_id,
        "private": case.private,
        "contract_type": case.contract_type,
        "passed": False,
        "duration_ms": elapsed_seconds * 1000,
        "observed_hit_count": 0,
        "error_type": type(error).__name__,
    }


def _aggregate_smoke(cases: list[dict[str, Any]]) -> dict[str, Any]:
    durations = sorted(float(case["duration_ms"]) for case in cases)
    passed = sum(1 for case in cases if case["passed"])
    contract_types: dict[str, int] = {}
    error_types: dict[str, int] = {}
    for case in cases:
        contract_type = str(case["contract_type"] or "auto")
        contract_types[contract_type] = contract_types.get(contract_type, 0) + 1
        if case["error_type"]:
            error_type = str(case["error_type"])
            error_types[error_type] = error_types.get(error_type, 0) + 1
    return {
        "cases": len(cases),
        "passed_cases": passed,
        "failed_cases": len(cases) - passed,
        "success_rate": passed / len(cases) if cases else 1.0,
        "observed_hits": sum(int(case["observed_hit_count"]) for case in cases),
        "duration_ms": {
            "total": sum(durations),
            "p50": _percentile(durations, 0.50),
            "p95": _percentile(durations, 0.95),
            "max": durations[-1] if durations else 0.0,
        },
        "contract_types": dict(sorted(contract_types.items())),
        "error_types": dict(sorted(error_types.items())),
    }


def _percentile(values: list[float], percentile: float) -> float:
    if not values:
        return 0.0
    position = (len(values) - 1) * percentile
    lower = int(position)
    upper = min(lower + 1, len(values) - 1)
    fraction = position - lower
    return values[lower] + (values[upper] - values[lower]) * fraction


def _resolver_identity(resolver: Callable[[EvalCase], Any]) -> dict[str, Any]:
    identity = getattr(resolver, "identity", None)
    if callable(identity):
        value = identity()
        if isinstance(value, dict):
            return value
    return {
        "resolver": getattr(resolver, "__qualname__", type(resolver).__name__),
    }


def _aggregate_metrics(cases: list[dict[str, Any]]) -> dict[str, Any]:
    count = len(cases)
    tp = sum(int(case["tp"]) for case in cases)
    fp = sum(int(case["fp"]) for case in cases)
    fn = sum(int(case["fn"]) for case in cases)
    passed = sum(1 for case in cases if case["passed"])
    complete_unexpected = sum(
        len(case["unexpected"])
        for case in cases
        if case["label_policy"] == "complete"
    )
    review_queue = sum(
        len(case["unexpected"])
        for case in cases
        if case["label_policy"] == "partial"
    )
    complete_cases = [case for case in cases if case["label_policy"] == "complete"]
    complete_tp = sum(int(case["tp"]) for case in complete_cases)
    complete_fp = sum(int(case["fp"]) for case in complete_cases)
    partial_cases = [case for case in cases if case["label_policy"] == "partial"]
    partial_hits = sum(len(case["hits"]) for case in partial_cases)
    return {
        "cases": count,
        "passed_cases": passed,
        "failed_cases": count - passed,
        "true_positives": tp,
        "false_positives": fp,
        "false_negatives": fn,
        "micro_recall": tp / (tp + fn) if tp + fn else 1.0,
        "micro_precision": tp / (tp + fp) if tp + fp else 1.0,
        "macro_recall": sum(case["recall"] for case in cases) / count if count else 0.0,
        "macro_precision": sum(case["precision"] for case in cases) / count if count else 0.0,
        "missed": sum(len(case["missed"]) for case in cases),
        "must_not_violations": sum(len(case["violations"]) for case in cases),
        "complete_unexpected": complete_unexpected,
        "review_queue": review_queue,
        "verified_complete_precision": (
            complete_tp / (complete_tp + complete_fp)
            if complete_tp + complete_fp
            else 1.0
        ),
        "verified_complete_cases": len(complete_cases),
        "partial_unexpected_rate": review_queue / partial_hits if partial_hits else 0.0,
        "partial_cases": len(partial_cases),
    }


def _build_slices(cases: list[dict[str, Any]]) -> dict[str, dict[str, dict[str, Any]]]:
    result: dict[str, dict[str, dict[str, Any]]] = {}
    for dimension in ("contract_type", "perspective", "risk", "split"):
        groups: dict[str, list[dict[str, Any]]] = {}
        for case in cases:
            values = case[dimension] if dimension == "risk" else [case[dimension]]
            for value in values:
                groups.setdefault(str(value), []).append(case)
        result[dimension] = {
            value: _aggregate_metrics(group) for value, group in sorted(groups.items())
        }
    return result


def _build_rule_slices(cases: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Per-rule TP/FN/violation/unexpected counts across labeled public cases.

    没有 rule 维度切片时,单条规则的回归(如 none_of 误杀正例)会淹没在
    micro 指标里;这里把每条规则的表现单列,作为规则迭代的防护网。
    """
    stats: dict[str, dict[str, int]] = {}

    def entry(rule_id: str) -> dict[str, int]:
        return stats.setdefault(
            rule_id,
            {
                "expected_cases": 0,
                "true_positives": 0,
                "false_negatives": 0,
                "must_not_violations": 0,
                "complete_unexpected": 0,
                "review_queue": 0,
            },
        )

    for case in cases:
        complete = case["label_policy"] == "complete"
        for rule_id in case["matched"]:
            item = entry(str(rule_id))
            item["expected_cases"] += 1
            item["true_positives"] += 1
        for rule_id in case["missed"]:
            item = entry(str(rule_id))
            item["expected_cases"] += 1
            item["false_negatives"] += 1
        for rule_id in case["violations"]:
            entry(str(rule_id))["must_not_violations"] += 1
        for rule_id in case["unexpected"]:
            if complete:
                entry(str(rule_id))["complete_unexpected"] += 1
            else:
                entry(str(rule_id))["review_queue"] += 1

    result: dict[str, dict[str, Any]] = {}
    for rule_id, item in sorted(stats.items()):
        tp = item["true_positives"]
        fn = item["false_negatives"]
        fp = item["must_not_violations"] + item["complete_unexpected"]
        result[rule_id] = {
            **item,
            "recall": tp / (tp + fn) if tp + fn else 1.0,
            "precision": tp / (tp + fp) if tp + fp else 1.0,
        }
    return result


def _build_rule_coverage(
    rule_slices: dict[str, dict[str, Any]],
    known_rule_ids: list[str] | None,
    example_rule_ids: list[str] | None = None,
) -> dict[str, Any]:
    """Report which ruleset rules have no positive labels in the evaluation set."""
    rules_with_positives = sorted(
        rule_id
        for rule_id, item in rule_slices.items()
        if item["expected_cases"] > 0
    )
    coverage: dict[str, Any] = {
        "rules_with_positive_labels": len(rules_with_positives),
    }
    if known_rule_ids is not None:
        known = sorted(set(known_rule_ids))
        positives = set(rules_with_positives)
        with_examples = set(example_rule_ids or [])
        coverage["rules_total"] = len(known)
        coverage["zero_positive_rules"] = [
            rule_id for rule_id in known if rule_id not in positives
        ]
        # 评估集没有正例、且规则自身也没有 examples 微用例 —— 真正无保护的规则
        coverage["unprotected_rules"] = [
            rule_id
            for rule_id in known
            if rule_id not in positives and rule_id not in with_examples
        ]
    else:
        # resolver 未暴露规则清单(如测试用的 lambda)时无法判定全集
        coverage["rules_total"] = None
        coverage["zero_positive_rules"] = []
        coverage["unprotected_rules"] = []
    return coverage


def _resolver_rule_ids(resolver: Callable[[EvalCase], Any]) -> list[str] | None:
    return _resolver_id_list(resolver, "rule_ids")


def _resolver_example_rule_ids(resolver: Callable[[EvalCase], Any]) -> list[str] | None:
    return _resolver_id_list(resolver, "example_rule_ids")


def _resolver_id_list(
    resolver: Callable[[EvalCase], Any],
    method_name: str,
) -> list[str] | None:
    getter = getattr(resolver, method_name, None)
    if not callable(getter):
        return None
    try:
        value = getter()
    except Exception:  # noqa: BLE001 - coverage 信息缺失不应中断评估
        return None
    if isinstance(value, (list, tuple, set, frozenset)):
        return [str(item) for item in value if str(item).strip()]
    return None


def _normalize_quality_gates(value: Any) -> dict[str, float | int]:
    if value in (None, {}):
        return dict(DEFAULT_QUALITY_GATES)
    if not isinstance(value, dict):
        raise SuiteValidationError("quality_gates must be an object")
    unknown = set(value) - _GATE_KEYS
    if unknown:
        raise SuiteValidationError(f"unsupported quality gate: {sorted(unknown)[0]}")
    normalized: dict[str, float | int] = {}
    for name, threshold in value.items():
        if isinstance(threshold, bool) or not isinstance(threshold, (int, float)):
            raise SuiteValidationError(f"quality gate {name} must be numeric")
        if name.startswith("min_"):
            number = float(threshold)
            if not 0 <= number <= 1:
                raise SuiteValidationError(f"quality gate {name} must be between 0 and 1")
            normalized[name] = number
        else:
            if int(threshold) != threshold or threshold < 0:
                raise SuiteValidationError(f"quality gate {name} must be a non-negative integer")
            normalized[name] = int(threshold)
    return normalized


def _samples_root(path: Path, manifest: dict[str, Any], *, legacy: bool) -> Path:
    if legacy:
        return _legacy_samples_root(path)
    configured = str(manifest.get("samples_root") or ".")
    return (path.parent / configured).resolve()


def _legacy_samples_root(path: Path) -> Path:
    if path.parent.name == "eval":
        return (path.parent.parent / "samples").resolve()
    return path.parent.resolve()


def _project_root() -> Path:
    return Path(__file__).resolve().parent.parent


def _logical_project_path(path: Path) -> str:
    resolved = path.resolve()
    root = _project_root().resolve()
    if resolved.is_relative_to(root):
        return resolved.relative_to(root).as_posix()
    return path.name


def _rule_ids(value: Any, case_id: str, field: str) -> list[str]:
    if not isinstance(value, list):
        raise SuiteValidationError(f"case {case_id} {field} must be an array")
    normalized = [str(item).strip() for item in value]
    if any(not item for item in normalized):
        raise SuiteValidationError(f"case {case_id} {field} contains an empty rule id")
    if len(normalized) != len(set(normalized)):
        raise SuiteValidationError(f"case {case_id} {field} contains duplicate rule ids")
    return normalized


def _label_policy(value: Any) -> str:
    normalized = str(value or "").strip()
    if normalized == "partial_unlabeled":
        normalized = "unlabeled"
    if normalized not in LABEL_POLICIES:
        raise SuiteValidationError(
            "label_policy must be complete, partial, or partial_unlabeled"
        )
    return normalized


def _non_empty_text(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise SuiteValidationError(f"manifest {label} must be a non-empty string")
    return value.strip()


def _normalized_cases_sha256(cases: tuple[EvalCase, ...]) -> str:
    payload = [
        {
            "id": case.case_id,
            "file": case.file_name if case.text is None else None,
            "text": case.text,
            "expected_rule_ids": list(case.expected_rule_ids),
            "must_not_hit": list(case.must_not_hit),
            "label_policy": case.label_policy,
            "contract_type": case.contract_type,
            "perspective": case.perspective,
            "risk": list(case.risk_tags),
            "split": case.split,
        }
        for case in cases
    ]
    return dataset_sha256(payload)
