"""PostgreSQL integration tests for autonomous iteration state."""
from __future__ import annotations

import os
import hashlib
import json
import uuid
from datetime import datetime, timezone

import pytest

from app.rule_artifacts import (
    build_rule_artifact_manifest,
    canonical_sha256,
    create_rule_artifact_attestation,
)


@pytest.fixture
def store():
    database_url = os.getenv("TEST_DATABASE_URL")
    if not database_url:
        pytest.skip("Set TEST_DATABASE_URL to run iteration integration tests")
    from app.postgres_store import PostgresStore

    value = PostgresStore(database_url)
    try:
        yield value
    finally:
        value.close()


def test_iteration_status_compare_and_set_and_event_stream(store):
    iteration_id = f"iter-{uuid.uuid4().hex[:12]}"
    run = {
        "iteration_id": iteration_id,
        "candidate_id": "cand-test",
        "mode": "manual",
        "status": "pending",
        "baseline_revision": 1,
        "policy": {},
        "result": {},
        "created_at": datetime.now(timezone.utc).isoformat(),
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }
    store.views.iterations.create_iteration_run(run)

    updated = store.views.iterations.update_iteration_run_if_status(
        iteration_id,
        "pending",
        {"status": "evaluating"},
    )
    stale = store.views.iterations.update_iteration_run_if_status(
        iteration_id,
        "pending",
        {"status": "failed"},
    )
    store.views.iterations.add_iteration_event(iteration_id, "iteration.evaluating", {"actor": "system"})

    assert updated is not None
    assert updated["status"] == "evaluating"
    assert stale is None
    events = store.views.iterations.list_iteration_events(iteration_id)
    assert events[-1]["event_type"] == "iteration.evaluating"


def test_iteration_creation_rolls_back_run_and_event_when_audit_fails(
    store, monkeypatch
):
    from app.postgres_store import AuditWriteError

    iteration_id = f"iter-audit-{uuid.uuid4().hex[:10]}"
    now = datetime.now(timezone.utc).isoformat()
    run = {
        "iteration_id": iteration_id,
        "candidate_id": f"cand-{uuid.uuid4().hex[:10]}",
        "mode": "manual",
        "status": "pending",
        "baseline_revision": 1,
        "policy": {},
        "result": {},
        "created_at": now,
        "updated_at": now,
    }

    def fail_audit(*_args, **_kwargs):
        raise AuditWriteError("forced iteration create audit failure")

    monkeypatch.setattr(store, "_append_audit_record_with_cursor", fail_audit)
    with pytest.raises(AuditWriteError, match="forced iteration create audit failure"):
        store.views.iterations.create_iteration_run_with_event_and_audit(
            run,
            "iteration.created",
            {"mode": "manual"},
            {
                "action": "iteration.create",
                "resource_type": "iteration",
                "resource_id": iteration_id,
                "detail": {},
            },
        )

    assert store.views.iterations.get_iteration_run(iteration_id) is None
    assert store.views.iterations.list_iteration_events(iteration_id) == []


def test_terminal_iteration_delete_is_atomic_and_running_iteration_is_protected(store):
    running_id = f"iter-running-{uuid.uuid4().hex[:10]}"
    terminal_id = f"iter-terminal-{uuid.uuid4().hex[:10]}"
    now = datetime.now(timezone.utc).isoformat()
    for iteration_id, status in ((running_id, "evaluating"), (terminal_id, "failed")):
        store.views.iterations.create_iteration_run(
            {
                "iteration_id": iteration_id,
                "candidate_id": f"cand-{iteration_id}",
                "mode": "manual",
                "status": status,
                "baseline_revision": 1,
                "policy": {},
                "result": {},
                "created_at": now,
                "updated_at": now,
            }
        )
        store.views.iterations.add_iteration_event(iteration_id, f"iteration.{status}", {})

    with pytest.raises(ValueError, match="运行中的迭代不能删除"):
        store.views.iterations.delete_iteration_run(running_id)
    assert store.views.iterations.get_iteration_run(running_id) is not None

    deleted = store.views.iterations.delete_iteration_run(
        terminal_id,
        audit_detail={"reason": "operator cleanup"},
        actor_id="admin-1",
        credential_id="credential-admin-1",
    )
    assert deleted is not None
    assert store.views.iterations.get_iteration_run(terminal_id) is None
    assert store.views.iterations.list_iteration_events(terminal_id) == []
    audits = [
        item for item in store.views.audit.list_audit_logs(limit=100)
        if item.action == "iteration.delete" and item.resource_id == terminal_id
    ]
    assert len(audits) == 1
    assert audits[0].actor_id == "admin-1"

    store.views.iterations.update_iteration_run_if_status(running_id, "evaluating", {"status": "failed"})
    store.views.iterations.delete_iteration_run(running_id)


def test_iteration_promotion_is_atomic_with_candidate_runtime_and_audit(
    store,
    monkeypatch,
):
    from app.postgres_store import AuditWriteError

    iteration_id = f"iter-{uuid.uuid4().hex[:12]}"
    candidate_id = f"cand-{uuid.uuid4().hex[:12]}"
    current = store.views.rules.get_rule_runtime_state()
    baseline_revision = current["revision"] if current else 0
    store.views.rules.create_rule_candidate(
        {
            "candidate_id": candidate_id,
            "rule_id": "R-TEST",
            "title": "iteration",
            "action": "promote",
            "priority": "medium",
            "recommendation": "iteration",
            "examples": [],
            "status": "open",
            "created_by": "maker-1",
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
    )
    now = datetime.now(timezone.utc).isoformat()
    evaluated_snapshot = {
        "version": "baseline-version",
        "contract_type": "general_commercial",
        "aliases": {},
        "rules": [],
    }
    artifact_sha256 = hashlib.sha256(
        json.dumps(
            evaluated_snapshot,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    ).hexdigest()
    evaluation_artifact = {
        "baseline": {"cases": 50, "average_recall": 1.0},
        "candidate": {"cases": 50, "average_recall": 1.0},
        "quality_gate": {"passed": True},
        "candidate_snapshot_sha256": artifact_sha256,
    }
    evaluation_artifact_sha256 = canonical_sha256(evaluation_artifact)
    store.views.iterations.create_iteration_run(
        {
            "iteration_id": iteration_id,
            "candidate_id": candidate_id,
            "mode": "manual",
            "status": "awaiting_approval",
            "baseline_revision": baseline_revision,
            "proposer_actor": "maker-1",
            "policy": {},
            "result": {
                "artifact_sha256": artifact_sha256,
                "evaluation_artifact_sha256": evaluation_artifact_sha256,
            },
            "artifacts": {
                "candidate_snapshot": evaluated_snapshot,
                "evaluation_artifact": evaluation_artifact,
            },
            "created_at": now,
            "updated_at": now,
        }
    )
    version_id = f"rules-{uuid.uuid4().hex[:12]}"
    snapshot = {"version": version_id, "contract_type": "general_commercial", "aliases": {}, "rules": []}
    version = {
        "version_id": version_id,
        "created_at": now,
        "message": "iteration promotion",
        "rule_count": 0,
        "snapshot": snapshot,
        "parent_version_id": None,
        "base_revision": baseline_revision,
        "iteration_id": iteration_id,
        "evaluation_artifact_sha256": evaluation_artifact_sha256,
    }
    manifest = build_rule_artifact_manifest(
        snapshot=snapshot,
        version_id=version_id,
        parent_version_id=None,
        base_revision=baseline_revision,
        iteration_id=iteration_id,
        evaluation_artifact_sha256=evaluation_artifact_sha256,
    )
    version["artifact_attestation"] = create_rule_artifact_attestation(manifest)

    unrelated_candidate_id = f"cand-unrelated-{uuid.uuid4().hex[:10]}"
    store.views.rules.create_rule_candidate(
        {
            "candidate_id": unrelated_candidate_id,
            "rule_id": "R-UNRELATED",
            "title": "unrelated candidate",
            "action": "narrow",
            "priority": "low",
            "recommendation": "must not be promoted by another iteration",
            "examples": [],
            "status": "open",
            "created_by": "other-maker",
            "created_at": now,
        }
    )
    assert store.views.canary.promote_iteration_and_candidate(
        iteration_id,
        expected_status="awaiting_approval",
        candidate_id=unrelated_candidate_id,
        version=version,
        snapshot=snapshot,
        expected_revision=baseline_revision,
        actor="approver-1",
        artifact_sha256=artifact_sha256,
    ) is None
    unrelated = next(
        item for item in store.views.rules.list_rule_candidates("all")
        if item["candidate_id"] == unrelated_candidate_id
    )
    assert unrelated["status"] == "open"

    promoted = store.views.canary.promote_iteration_and_candidate(
        iteration_id,
        expected_status="awaiting_approval",
        candidate_id=candidate_id,
        version=version,
        snapshot=snapshot,
        expected_revision=baseline_revision,
        actor="maker-1",
        artifact_sha256=artifact_sha256,
    )

    assert promoted is None
    candidate = next(
        item for item in store.views.rules.list_rule_candidates("all")
        if item["candidate_id"] == candidate_id
    )
    assert candidate["status"] == "open"

    unsigned_by_omission = dict(version)
    unsigned_by_omission.pop("artifact_attestation")
    from app.rule_artifacts import RuleArtifactError

    with pytest.raises(RuleArtifactError, match="no explicit"):
        store.views.canary.promote_iteration_and_candidate(
            iteration_id,
            expected_status="awaiting_approval",
            candidate_id=candidate_id,
            version=unsigned_by_omission,
            snapshot=snapshot,
            expected_revision=baseline_revision,
            actor="approver-1",
            artifact_sha256=artifact_sha256,
        )
    assert store.views.rules.get_rule_version_record(version_id) is None
    assert store.views.iterations.list_iteration_approvals(iteration_id) == []

    tampered_snapshot = dict(snapshot, rules=[{"id": "R-TAMPERED"}])
    tampered_version = dict(version, snapshot=tampered_snapshot)
    assert store.views.canary.promote_iteration_and_candidate(
        iteration_id,
        expected_status="awaiting_approval",
        candidate_id=candidate_id,
        version=tampered_version,
        snapshot=tampered_snapshot,
        expected_revision=baseline_revision,
        actor="approver-1",
        artifact_sha256=artifact_sha256,
    ) is None
    assert store.views.iterations.list_iteration_approvals(iteration_id) == []

    runtime_before_audit_failure = store.views.rules.get_rule_runtime_state()
    audit_chain_before_failure = store.views.audit.verify_audit_chain()
    with monkeypatch.context() as patch:
        patch.setattr(
            store,
            "_append_audit_with_cursor",
            lambda *_args, **_kwargs: (_ for _ in ()).throw(
                AuditWriteError("injected audit failure")
            ),
        )
        with pytest.raises(AuditWriteError, match="injected audit failure"):
            store.views.canary.promote_iteration_and_candidate(
                iteration_id,
                expected_status="awaiting_approval",
                candidate_id=candidate_id,
                version=version,
                snapshot=snapshot,
                expected_revision=baseline_revision,
                actor="approver-1",
                credential_id="credential-approver-1",
                artifact_sha256=artifact_sha256,
            )

    assert store.views.iterations.get_iteration_run(iteration_id)["status"] == "awaiting_approval"
    candidate_after_failure = next(
        item for item in store.views.rules.list_rule_candidates("all")
        if item["candidate_id"] == candidate_id
    )
    assert candidate_after_failure["status"] == "open"
    assert store.views.iterations.list_iteration_approvals(iteration_id) == []
    assert store.views.rules.get_rule_version_record(version_id) is None
    assert store.views.rules.get_rule_runtime_state() == runtime_before_audit_failure
    assert store.views.audit.verify_audit_chain() == audit_chain_before_failure

    promoted = store.views.canary.promote_iteration_and_candidate(
        iteration_id,
        expected_status="awaiting_approval",
        candidate_id=candidate_id,
        version=version,
        snapshot=snapshot,
        expected_revision=baseline_revision,
        actor="approver-1",
        credential_id="credential-approver-1",
        artifact_sha256=artifact_sha256,
    )

    assert promoted is not None
    assert promoted["iteration"]["status"] == "promoted"
    assert promoted["candidate"]["status"] == "accepted"
    assert store.views.rules.get_rule_runtime_state()["active_version_id"] == version_id
    approvals = store.views.iterations.list_iteration_approvals(iteration_id)
    assert approvals == [
        {
            "actor_id": "approver-1",
            "artifact_sha256": artifact_sha256,
            "created_at": approvals[0]["created_at"],
        }
    ]
    approval_audits = [
        entry for entry in store.views.audit.list_audit_logs(limit=500)
        if entry.action == "iteration.approve" and entry.resource_id == iteration_id
    ]
    assert len(approval_audits) == 1
    approval_audit = approval_audits[0]
    assert approval_audit.actor_id == "approver-1"
    assert approval_audit.credential_id == "credential-approver-1"
    assert approval_audit.detail["target_version_id"] == version_id
    assert store.views.audit.verify_audit_chain()["valid"] is True
