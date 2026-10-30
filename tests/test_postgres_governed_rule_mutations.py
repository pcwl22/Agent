"""PostgreSQL rule mutations must fail closed with their compliance audit."""
from __future__ import annotations

import os
import uuid
from datetime import datetime, timezone

import pytest


@pytest.fixture
def governed_rule_store():
    database_url = os.getenv("TEST_DATABASE_URL")
    if not database_url:
        pytest.skip("Set TEST_DATABASE_URL to run governed rule mutation tests")

    import psycopg

    from app.postgres_store import PostgresStore

    tenant_id = f"tenant-rule-mutation-{uuid.uuid4().hex[:12]}"
    with psycopg.connect(database_url) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO tenants (tenant_id, display_name) VALUES (%s, %s)",
                (tenant_id, tenant_id),
            )
    owner = PostgresStore(database_url, pool_min_size=1, pool_max_size=2)
    store = owner.for_tenant(tenant_id)
    try:
        yield store
    finally:
        store.close()
        owner.close()


def _initial_snapshot(store):
    from app.agent import ContractReviewAgent

    agent = ContractReviewAgent()
    snapshot = agent.rule_engine.snapshot()
    saved = store.views.rules.save_rule_runtime_state(snapshot, expected_revision=0)
    assert saved is not None
    return snapshot, saved


def _signed_version(snapshot, *, version_id: str, base_revision: int, parent_version_id=None):
    from app.rule_artifacts import build_rule_artifact_manifest, create_rule_artifact_attestation

    version_snapshot = dict(snapshot)
    version_snapshot["rules"] = [dict(rule) for rule in snapshot["rules"]]
    version_snapshot["version"] = version_id
    manifest = build_rule_artifact_manifest(
        snapshot=version_snapshot,
        version_id=version_id,
        parent_version_id=parent_version_id,
        base_revision=base_revision,
        iteration_id=None,
        evaluation_artifact_sha256=None,
    )
    version = {
        "version_id": version_id,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "message": f"version {version_id}",
        "rule_count": len(version_snapshot["rules"]),
        "snapshot": version_snapshot,
        "parent_version_id": parent_version_id,
        "base_revision": base_revision,
        "iteration_id": None,
        "evaluation_artifact_sha256": None,
        "artifact_attestation": create_rule_artifact_attestation(manifest),
    }
    return version, version_snapshot


def test_postgres_rule_update_commits_runtime_and_audit_atomically(governed_rule_store):
    store = governed_rule_store
    snapshot, before = _initial_snapshot(store)
    updated_snapshot = dict(snapshot)
    updated_snapshot["rules"] = [dict(rule) for rule in snapshot["rules"]]
    target = updated_snapshot["rules"][0]
    target["enabled"] = not target.get("enabled", True)

    saved = store.views.rules.save_rule_runtime_state_with_audit(
        updated_snapshot,
        expected_revision=before["revision"],
        audit_action="rule.update",
        audit_resource_type="rule",
        audit_resource_id=target["id"],
        audit_detail={
            "enabled": target["enabled"],
            "actor_roles": ["rule_editor"],
            "actor_scopes": ["rules:write"],
        },
        actor_id="editor-1",
        credential_id="credential-editor-1",
    )

    after = store.views.rules.get_rule_runtime_state()
    audit = store.views.audit.list_audit_logs(limit=1)[0]
    assert after["revision"] == before["revision"] + 1
    assert saved["revision"] == after["revision"]
    assert after["rules"][0]["enabled"] is target["enabled"]
    assert audit.action == "rule.update"
    assert audit.resource_id == target["id"]
    assert audit.actor_id == "editor-1"
    assert audit.credential_id == "credential-editor-1"
    assert audit.detail["actor_roles"] == ["rule_editor"]
    assert audit.detail["actor_scopes"] == ["rules:write"]
    assert store.views.audit.verify_audit_chain()["valid"] is True


def test_postgres_rule_update_rolls_back_runtime_on_audit_failure(
    governed_rule_store,
    monkeypatch,
):
    from app.postgres_store import AuditWriteError
    store = governed_rule_store
    snapshot, database_before = _initial_snapshot(store)
    changed = dict(snapshot)
    changed["rules"] = [dict(rule) for rule in snapshot["rules"]]
    target = changed["rules"][0]
    target["enabled"] = not target.get("enabled", True)
    chain_before = store.views.audit.verify_audit_chain()

    def fail_audit(*_args, **_kwargs):
        raise AuditWriteError("forced audit failure")

    monkeypatch.setattr(store, "_append_audit_with_cursor", fail_audit)

    with pytest.raises(AuditWriteError, match="forced audit failure"):
        store.views.rules.save_rule_runtime_state_with_audit(
            changed,
            expected_revision=database_before["revision"],
            audit_action="rule.update",
            audit_resource_type="rule",
            audit_resource_id=target["id"],
            audit_detail={"enabled": target["enabled"]},
        )

    assert store.views.rules.get_rule_runtime_state() == database_before
    assert store.views.audit.verify_audit_chain() == chain_before


def test_postgres_rule_mutation_cas_conflict_does_not_append_audit(governed_rule_store):
    store = governed_rule_store
    snapshot, before = _initial_snapshot(store)
    changed = dict(snapshot)
    changed["rules"] = [dict(rule) for rule in snapshot["rules"]]
    changed["rules"][0]["enabled"] = not changed["rules"][0].get("enabled", True)
    chain_before = store.views.audit.verify_audit_chain()

    saved = store.views.rules.save_rule_runtime_state_with_audit(
        changed,
        expected_revision=before["revision"] + 99,
        audit_action="rule.update",
        audit_resource_type="rule",
        audit_resource_id=changed["rules"][0]["id"],
        audit_detail={"enabled": changed["rules"][0]["enabled"]},
    )

    assert saved is None
    assert store.views.rules.get_rule_runtime_state() == before
    assert store.views.audit.verify_audit_chain() == chain_before


def test_postgres_rule_delete_commits_runtime_and_audit_atomically(governed_rule_store):
    store = governed_rule_store
    snapshot, before = _initial_snapshot(store)
    target = snapshot["rules"][0]
    changed = dict(snapshot)
    changed["rules"] = [dict(rule) for rule in snapshot["rules"][1:]]

    saved = store.views.rules.save_rule_runtime_state_with_audit(
        changed,
        expected_revision=before["revision"],
        audit_action="rule.delete",
        audit_resource_type="rule",
        audit_resource_id=target["id"],
        audit_detail=target,
        actor_id="editor-2",
        credential_id="credential-editor-2",
    )

    after = store.views.rules.get_rule_runtime_state()
    audit = store.views.audit.list_audit_logs(limit=1)[0]
    assert after["revision"] == before["revision"] + 1
    assert saved["revision"] == after["revision"]
    assert all(rule["id"] != target["id"] for rule in after["rules"])
    assert audit.action == "rule.delete"
    assert audit.resource_id == target["id"]
    assert store.views.audit.verify_audit_chain()["valid"] is True


def test_postgres_rule_delete_rolls_back_runtime_on_audit_failure(
    governed_rule_store,
    monkeypatch,
):
    from app.postgres_store import AuditWriteError
    store = governed_rule_store
    snapshot, database_before = _initial_snapshot(store)
    target = snapshot["rules"][0]
    changed = dict(snapshot)
    changed["rules"] = [dict(rule) for rule in snapshot["rules"][1:]]
    chain_before = store.views.audit.verify_audit_chain()

    def fail_audit(*_args, **_kwargs):
        raise AuditWriteError("forced audit failure")

    monkeypatch.setattr(store, "_append_audit_with_cursor", fail_audit)

    with pytest.raises(AuditWriteError, match="forced audit failure"):
        store.views.rules.save_rule_runtime_state_with_audit(
            changed,
            expected_revision=database_before["revision"],
            audit_action="rule.delete",
            audit_resource_type="rule",
            audit_resource_id=target["id"],
            audit_detail=target,
        )

    assert store.views.rules.get_rule_runtime_state() == database_before
    assert store.views.audit.verify_audit_chain() == chain_before


def test_postgres_rule_version_save_activate_and_audit_commit_together(governed_rule_store):
    store = governed_rule_store
    snapshot, before = _initial_snapshot(store)
    version_id = f"rules-save-{uuid.uuid4().hex[:12]}"
    version, version_snapshot = _signed_version(
        snapshot,
        version_id=version_id,
        base_revision=before["revision"],
    )

    saved = store.views.rules.save_rule_version_and_activate_with_audit(
        version,
        version_snapshot,
        expected_revision=before["revision"],
        audit_action="rule.version.save",
        audit_resource_type="rule_version",
        audit_resource_id=version_id,
        audit_detail={"message": version["message"], "actor_roles": ["rule_editor"]},
        actor_id="editor-save",
        credential_id="credential-save",
    )

    runtime = store.views.rules.get_rule_runtime_state()
    audit = store.views.audit.list_audit_logs(limit=1)[0]
    assert saved == {
        "revision": before["revision"] + 1,
        "active_version_id": version_id,
    }
    assert runtime["active_version_id"] == version_id
    assert store.views.rules.get_rule_version_record(version_id)["snapshot"] == version_snapshot
    assert audit.action == "rule.version.save"
    assert audit.actor_id == "editor-save"


def test_postgres_rule_version_save_rolls_back_insert_and_activation_on_audit_failure(
    governed_rule_store,
    monkeypatch,
):
    from app.postgres_store import AuditWriteError

    store = governed_rule_store
    snapshot, before = _initial_snapshot(store)
    version_id = f"rules-save-fail-{uuid.uuid4().hex[:12]}"
    version, version_snapshot = _signed_version(
        snapshot,
        version_id=version_id,
        base_revision=before["revision"],
    )
    chain_before = store.views.audit.verify_audit_chain()

    def fail_audit(*_args, **_kwargs):
        raise AuditWriteError("forced version save audit failure")

    monkeypatch.setattr(store, "_append_audit_with_cursor", fail_audit)
    with pytest.raises(AuditWriteError, match="forced version save audit failure"):
        store.views.rules.save_rule_version_and_activate_with_audit(
            version,
            version_snapshot,
            expected_revision=before["revision"],
            audit_action="rule.version.save",
            audit_resource_type="rule_version",
            audit_resource_id=version_id,
            audit_detail={"message": version["message"]},
        )

    assert store.views.rules.get_rule_version_record(version_id) is None
    assert store.views.rules.get_rule_runtime_state() == before
    assert store.views.audit.verify_audit_chain() == chain_before


def test_postgres_rule_version_save_cas_conflict_leaves_no_orphan_version(governed_rule_store):
    store = governed_rule_store
    snapshot, before = _initial_snapshot(store)
    version_id = f"rules-save-stale-{uuid.uuid4().hex[:12]}"
    version, version_snapshot = _signed_version(
        snapshot,
        version_id=version_id,
        base_revision=before["revision"],
    )
    chain_before = store.views.audit.verify_audit_chain()

    saved = store.views.rules.save_rule_version_and_activate_with_audit(
        version,
        version_snapshot,
        expected_revision=before["revision"] + 99,
        audit_action="rule.version.save",
        audit_resource_type="rule_version",
        audit_resource_id=version_id,
        audit_detail={},
    )

    assert saved is None
    assert store.views.rules.get_rule_version_record(version_id) is None
    assert store.views.rules.get_rule_runtime_state() == before
    assert store.views.audit.verify_audit_chain() == chain_before


def test_postgres_non_active_version_delete_and_audit_commit_together(governed_rule_store):
    store = governed_rule_store
    snapshot, before = _initial_snapshot(store)
    version_id = f"rules-delete-{uuid.uuid4().hex[:12]}"
    version, _version_snapshot = _signed_version(
        snapshot,
        version_id=version_id,
        base_revision=before["revision"],
    )
    store.views.rules.save_rule_version_record(version_id, version)

    deleted = store.views.rules.delete_rule_version_record_with_audit(
        version_id,
        audit_action="rule.version.delete",
        audit_resource_type="rule_version",
        audit_resource_id=version_id,
        audit_detail={"message": version["message"]},
        actor_id="editor-delete",
        credential_id="credential-delete",
    )

    assert deleted is True
    assert store.views.rules.get_rule_version_record(version_id) is None
    assert store.views.audit.list_audit_logs(limit=1)[0].action == "rule.version.delete"


def test_postgres_active_version_delete_conflicts_without_audit(governed_rule_store):
    store = governed_rule_store
    snapshot, before = _initial_snapshot(store)
    version_id = f"rules-active-{uuid.uuid4().hex[:12]}"
    version, version_snapshot = _signed_version(
        snapshot,
        version_id=version_id,
        base_revision=before["revision"],
    )
    activated = store.views.rules.save_rule_version_and_activate(
        version,
        version_snapshot,
        expected_revision=before["revision"],
    )
    assert activated is not None
    chain_before = store.views.audit.verify_audit_chain()

    deleted = store.views.rules.delete_rule_version_record_with_audit(
        version_id,
        audit_action="rule.version.delete",
        audit_resource_type="rule_version",
        audit_resource_id=version_id,
        audit_detail={},
    )

    assert deleted is False
    assert store.views.rules.get_rule_version_record(version_id) is not None
    assert store.views.audit.verify_audit_chain() == chain_before


def test_postgres_version_delete_rolls_back_on_audit_failure(governed_rule_store, monkeypatch):
    from app.postgres_store import AuditWriteError

    store = governed_rule_store
    snapshot, before = _initial_snapshot(store)
    version_id = f"rules-delete-fail-{uuid.uuid4().hex[:12]}"
    version, _version_snapshot = _signed_version(
        snapshot,
        version_id=version_id,
        base_revision=before["revision"],
    )
    store.views.rules.save_rule_version_record(version_id, version)
    chain_before = store.views.audit.verify_audit_chain()

    def fail_audit(*_args, **_kwargs):
        raise AuditWriteError("forced version delete audit failure")

    monkeypatch.setattr(store, "_append_audit_with_cursor", fail_audit)
    with pytest.raises(AuditWriteError, match="forced version delete audit failure"):
        store.views.rules.delete_rule_version_record_with_audit(
            version_id,
            audit_action="rule.version.delete",
            audit_resource_type="rule_version",
            audit_resource_id=version_id,
            audit_detail={},
        )

    assert store.views.rules.get_rule_version_record(version_id) is not None
    assert store.views.audit.verify_audit_chain() == chain_before


def test_postgres_rule_runtime_rollback_verifies_version_and_audits(governed_rule_store):
    store = governed_rule_store
    snapshot, before = _initial_snapshot(store)
    target_id = f"rules-rollback-{uuid.uuid4().hex[:12]}"
    version, target_snapshot = _signed_version(
        snapshot,
        version_id=target_id,
        base_revision=before["revision"],
    )
    target_snapshot["rules"][0]["enabled"] = False
    version, target_snapshot = _signed_version(
        target_snapshot,
        version_id=target_id,
        base_revision=before["revision"],
    )
    store.views.rules.save_rule_version_record(target_id, version)

    rolled_back = store.views.rules.rollback_rule_runtime_with_audit(
        target_id,
        expected_revision=before["revision"],
        audit_action="rule.version.rollback",
        audit_resource_type="rule_version",
        audit_resource_id=target_id,
        audit_detail={"message": "rollback"},
        actor_id="release-manager",
        credential_id="credential-release",
    )

    runtime = store.views.rules.get_rule_runtime_state()
    assert rolled_back["active_version_id"] == target_id
    assert rolled_back["snapshot"] == target_snapshot
    assert runtime["active_version_id"] == target_id
    assert runtime["rules"][0]["enabled"] is False
    assert store.views.audit.list_audit_logs(limit=1)[0].action == "rule.version.rollback"


def test_postgres_rule_runtime_rollback_rejects_tampered_artifact(governed_rule_store):
    from app.rule_artifacts import RuleArtifactError

    store = governed_rule_store
    snapshot, before = _initial_snapshot(store)
    target_id = f"rules-tampered-{uuid.uuid4().hex[:12]}"
    version, _target_snapshot = _signed_version(
        snapshot,
        version_id=target_id,
        base_revision=before["revision"],
    )
    version["snapshot"]["rules"][0]["enabled"] = False
    store.views.rules.save_rule_version_record(target_id, version)
    chain_before = store.views.audit.verify_audit_chain()

    with pytest.raises(RuleArtifactError):
        store.views.rules.rollback_rule_runtime_with_audit(
            target_id,
            expected_revision=before["revision"],
            audit_action="rule.version.rollback",
            audit_resource_type="rule_version",
            audit_resource_id=target_id,
            audit_detail={},
        )

    assert store.views.rules.get_rule_runtime_state() == before
    assert store.views.audit.verify_audit_chain() == chain_before


def test_postgres_rule_runtime_rollback_rolls_back_on_audit_failure(
    governed_rule_store,
    monkeypatch,
):
    from app.postgres_store import AuditWriteError

    store = governed_rule_store
    snapshot, before = _initial_snapshot(store)
    target_id = f"rules-rollback-fail-{uuid.uuid4().hex[:12]}"
    version, _target_snapshot = _signed_version(
        snapshot,
        version_id=target_id,
        base_revision=before["revision"],
    )
    store.views.rules.save_rule_version_record(target_id, version)
    chain_before = store.views.audit.verify_audit_chain()

    def fail_audit(*_args, **_kwargs):
        raise AuditWriteError("forced rollback audit failure")

    monkeypatch.setattr(store, "_append_audit_with_cursor", fail_audit)
    with pytest.raises(AuditWriteError, match="forced rollback audit failure"):
        store.views.rules.rollback_rule_runtime_with_audit(
            target_id,
            expected_revision=before["revision"],
            audit_action="rule.version.rollback",
            audit_resource_type="rule_version",
            audit_resource_id=target_id,
            audit_detail={},
        )

    assert store.views.rules.get_rule_runtime_state() == before
    assert store.views.audit.verify_audit_chain() == chain_before


def test_postgres_rule_runtime_rollback_cas_conflict_does_not_audit(governed_rule_store):
    store = governed_rule_store
    snapshot, before = _initial_snapshot(store)
    target_id = f"rules-rollback-stale-{uuid.uuid4().hex[:12]}"
    version, _target_snapshot = _signed_version(
        snapshot,
        version_id=target_id,
        base_revision=before["revision"],
    )
    store.views.rules.save_rule_version_record(target_id, version)
    chain_before = store.views.audit.verify_audit_chain()

    rolled_back = store.views.rules.rollback_rule_runtime_with_audit(
        target_id,
        expected_revision=before["revision"] + 99,
        audit_action="rule.version.rollback",
        audit_resource_type="rule_version",
        audit_resource_id=target_id,
        audit_detail={},
    )

    assert rolled_back is None
    assert store.views.rules.get_rule_runtime_state() == before
    assert store.views.audit.verify_audit_chain() == chain_before
