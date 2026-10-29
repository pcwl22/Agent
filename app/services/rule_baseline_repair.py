"""Governed repair of a production rule baseline that cannot be normally loaded."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
import uuid

from app.config import Settings, settings
from app.ports.review import RuleEngineOwner
from app.ports.views import StoreWithViews, view_for
from app.rule_artifacts import (
    RuleArtifactError,
    build_rule_artifact_manifest,
    create_rule_artifact_attestation,
    verify_rule_version_artifact,
)


class RuleBaselineRepairError(RuntimeError):
    """The baseline cannot be prepared, committed, or independently verified."""


@dataclass(frozen=True, slots=True)
class RuleBaselineRepairPlan:
    repair_required: bool
    current_revision: int
    current_active_version_id: str | None
    current_rule_count: int
    current_artifact_status: str
    candidate_rule_count: int
    candidate_artifact_status: str
    candidate_key_id: str | None
    candidate_version: dict[str, Any]
    candidate_snapshot: dict[str, Any]

    def public_summary(self) -> dict[str, Any]:
        return {
            "mode": "dry-run",
            "repair_required": self.repair_required,
            "current_revision": self.current_revision,
            "current_active_version_id": self.current_active_version_id,
            "current_rule_count": self.current_rule_count,
            "current_artifact_status": self.current_artifact_status,
            "candidate_version_id": self.candidate_version["version_id"],
            "candidate_rule_count": self.candidate_rule_count,
            "candidate_artifact_status": self.candidate_artifact_status,
            "candidate_key_id": self.candidate_key_id,
        }


@dataclass(frozen=True, slots=True)
class RuleBaselineRepairResult:
    applied: bool
    revision: int
    active_version_id: str
    rule_count: int
    artifact_status: str
    key_id: str | None
    audit_chain_valid: bool

    def public_summary(self) -> dict[str, Any]:
        return {
            "mode": "applied" if self.applied else "dry-run",
            "revision": self.revision,
            "active_version_id": self.active_version_id,
            "rule_count": self.rule_count,
            "artifact_status": self.artifact_status,
            "key_id": self.key_id,
            "audit_chain_valid": self.audit_chain_valid,
        }


def prepare_rule_baseline_repair(
    agent: RuleEngineOwner,
    store: StoreWithViews,
    *,
    config: Settings = settings,
    expected_rule_count: int = 40,
    message: str = "生产规则库初始化基线",
) -> RuleBaselineRepairPlan:
    """Build and verify a signed candidate without mutating persistence."""
    if expected_rule_count < 1:
        raise RuleBaselineRepairError("expected rule count must be positive")
    if not getattr(config, "is_production", False):
        raise RuleBaselineRepairError("baseline repair requires production configuration")
    required_methods = (
        "get_rule_runtime_state",
        "get_rule_version_record",
        "save_rule_version_and_activate_with_audit",
        "verify_audit_chain",
    )
    missing = [name for name in required_methods if not callable(getattr(view_for(store, name), name, None))]
    if missing:
        raise RuleBaselineRepairError(
            "store lacks governed PostgreSQL capabilities: " + ", ".join(missing)
        )

    state = store.views.rules.get_rule_runtime_state()
    current_revision = int(state.get("revision", 0)) if state else 0
    current_active_version_id = state.get("active_version_id") if state else None
    current_rules = list(state.get("rules") or []) if state else []
    current_artifact_status = "missing"
    current_artifact_verified = False
    if current_active_version_id:
        current_version = store.views.rules.get_rule_version_record(str(current_active_version_id))
        if current_version is None:
            current_artifact_status = "missing"
        else:
            current_artifact_status = str(
                (current_version.get("artifact_attestation") or {}).get("status") or "legacy"
            )
            if current_artifact_status == "signed" and state is not None:
                try:
                    verify_rule_version_artifact(
                        current_version,
                        active_without_state_fields(state),
                        config=config,
                    )
                    current_artifact_verified = True
                except RuleArtifactError:
                    current_artifact_status = "invalid"

    snapshot = agent.rule_engine.snapshot()
    rules = list(snapshot.get("rules") or [])
    if len(rules) != expected_rule_count:
        raise RuleBaselineRepairError(
            f"YAML baseline must contain exactly {expected_rule_count} rules; found {len(rules)}"
        )
    disabled = [str(rule.get("id") or "<missing-id>") for rule in rules if not rule.get("enabled", True)]
    if disabled:
        raise RuleBaselineRepairError(
            "all YAML baseline rules must be enabled; disabled: " + ", ".join(disabled)
        )

    version_id = datetime.now(UTC).strftime("rules-%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6]
    snapshot["version"] = version_id
    manifest = build_rule_artifact_manifest(
        snapshot=snapshot,
        version_id=version_id,
        parent_version_id=current_active_version_id,
        base_revision=current_revision,
        iteration_id=None,
        evaluation_artifact_sha256=None,
    )
    try:
        attestation = create_rule_artifact_attestation(manifest, config=config)
        version = {
            "version_id": version_id,
            "created_at": datetime.now(UTC).isoformat(),
            "message": message,
            "rule_count": len(rules),
            "snapshot": snapshot,
            "parent_version_id": current_active_version_id,
            "base_revision": current_revision,
            "iteration_id": None,
            "evaluation_artifact_sha256": None,
            "artifact_attestation": attestation,
        }
        identity = verify_rule_version_artifact(version, snapshot, config=config)
    except RuleArtifactError as exc:
        raise RuleBaselineRepairError(f"candidate artifact signing failed: {exc}") from exc
    if identity.get("status") != "signed":
        raise RuleBaselineRepairError("production baseline candidate is not signed")

    return RuleBaselineRepairPlan(
        repair_required=(
            len(current_rules) != expected_rule_count
            or current_artifact_status != "signed"
            or not current_artifact_verified
        ),
        current_revision=current_revision,
        current_active_version_id=str(current_active_version_id) if current_active_version_id else None,
        current_rule_count=len(current_rules),
        current_artifact_status=current_artifact_status,
        candidate_rule_count=len(rules),
        candidate_artifact_status=str(identity["status"]),
        candidate_key_id=identity.get("key_id"),
        candidate_version=version,
        candidate_snapshot=snapshot,
    )


def repair_rule_baseline(
    plan: RuleBaselineRepairPlan,
    store: StoreWithViews,
    *,
    config: Settings = settings,
) -> RuleBaselineRepairResult:
    """Atomically activate a prepared candidate, then independently verify it."""
    if not plan.repair_required:
        raise RuleBaselineRepairError("current production rule baseline does not require repair")
    chain_before = store.views.audit.verify_audit_chain()
    if not chain_before.get("valid"):
        raise RuleBaselineRepairError(
            "PostgreSQL audit chain verification failed before baseline activation"
        )
    version = plan.candidate_version
    snapshot = plan.candidate_snapshot
    saved = store.views.rules.save_rule_version_and_activate_with_audit(
        version,
        snapshot,
        expected_revision=plan.current_revision,
        audit_action="rule.baseline.repair",
        audit_resource_type="rule_version",
        audit_resource_id=str(version["version_id"]),
        audit_detail={
            "operation": "production_rule_baseline_repair",
            "previous_active_version_id": plan.current_active_version_id,
            "previous_artifact_status": plan.current_artifact_status,
            "previous_rule_count": plan.current_rule_count,
            "candidate_rule_count": plan.candidate_rule_count,
            "candidate_key_id": plan.candidate_key_id,
        },
        actor_id="production-rule-baseline-repair",
        credential_id="maintenance-cli",
        request_method="CLI",
        request_path="scripts.repair_production_rule_baseline",
    )
    if saved is None:
        raise RuleBaselineRepairError(
            "rule runtime was concurrently modified; no baseline was activated"
        )

    active = store.views.rules.get_rule_runtime_state()
    if active is None:
        raise RuleBaselineRepairError("runtime state is missing after baseline activation")
    active_version_id = str(active.get("active_version_id") or "")
    if active_version_id != version["version_id"]:
        raise RuleBaselineRepairError("active version does not match the repaired baseline")
    active_rules = list(active.get("rules") or [])
    if len(active_rules) != plan.candidate_rule_count:
        raise RuleBaselineRepairError("runtime rule count does not match the repaired baseline")
    stored_version = store.views.rules.get_rule_version_record(active_version_id)
    if stored_version is None:
        raise RuleBaselineRepairError("repaired baseline version cannot be read back")
    try:
        identity = verify_rule_version_artifact(stored_version, active_without_state_fields(active), config=config)
    except RuleArtifactError as exc:
        raise RuleBaselineRepairError(f"stored baseline verification failed: {exc}") from exc
    chain = store.views.audit.verify_audit_chain()
    if not chain.get("valid"):
        raise RuleBaselineRepairError("PostgreSQL audit chain verification failed")
    return RuleBaselineRepairResult(
        applied=True,
        revision=int(active["revision"]),
        active_version_id=active_version_id,
        rule_count=len(active_rules),
        artifact_status=str(identity["status"]),
        key_id=identity.get("key_id"),
        audit_chain_valid=True,
    )


def active_without_state_fields(state: dict[str, Any]) -> dict[str, Any]:
    return {
        key: value
        for key, value in state.items()
        if key not in {"revision", "active_version_id"}
    }
