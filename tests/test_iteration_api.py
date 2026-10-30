"""API integration tests for the governed autonomous-iteration control plane."""
from __future__ import annotations

import os
import uuid
from datetime import datetime, timezone

import pytest
from fastapi import Header
from fastapi.testclient import TestClient

from app.services.real_sample_labels import real_sample_label_fingerprint


def _seed_verified_real_samples(store, label: str) -> list[str]:
    text = "甲方应在收到发票后90日内付款。"
    rule_id = "R-PATTERN-PAYMENT-CYCLE"
    created_at = datetime.now(timezone.utc).isoformat()
    sample_ids: list[str] = []
    for index in range(40):
        sample_id = f"real-{label}-{uuid.uuid4().hex[:10]}-{index:02d}"
        sample_ids.append(sample_id)
        store.views.samples.create_real_sample(
            {
                "sample_id": sample_id,
                "name": sample_id,
                "source_label": "integration-test",
                "review_perspective": "party_a" if index % 2 == 0 else "party_b",
                "redacted_text": text,
                "expected_rule_ids": [rule_id],
                "must_not_hit": [],
                "example_fingerprints": [],
                "source_refs": [f"integration:{sample_id}"],
                "split": "validation",
                "label_provenance": {
                    "policy": "complete",
                    "status": "verified",
                    "source": "manual",
                    "derived_from_prediction": False,
                    "label_fingerprint": real_sample_label_fingerprint(text, [rule_id], []),
                    "labeled_by": "fixture-maker",
                    "labeled_at": created_at,
                    "verified_by": "fixture-checker",
                    "verified_at": created_at,
                },
                "created_at": created_at,
            }
        )
    return sample_ids


@pytest.fixture
def postgres_api(inmemory_store):
    database_url = os.getenv("TEST_DATABASE_URL")
    if not database_url:
        pytest.skip("Set TEST_DATABASE_URL to run iteration API integration tests")

    from app import api, dependencies
    from app.agent import ContractReviewAgent
    from app.auth import ActorContext, get_actor_context
    from app.postgres_store import PostgresStore

    def test_actor_context(
        x_test_actor: str = Header(default="maker-1", alias="X-Test-Actor"),
    ) -> ActorContext:
        return ActorContext(
            actor_id=x_test_actor,
            roles=frozenset({"system_admin"}),
            scopes=frozenset({"*"}),
            auth_method="test_override",
            tenant_id="default",
            credential_id=f"credential-{x_test_actor}",
        )

    store = PostgresStore(database_url)
    agent = ContractReviewAgent()
    base_snapshot = agent.rule_engine.snapshot()
    current = store.views.rules.get_rule_runtime_state()
    saved = store.views.rules.save_rule_runtime_state(
        base_snapshot,
        expected_revision=current["revision"] if current else 0,
        active_version_id=None,
    )
    assert saved is not None
    agent.rule_engine._shared_revision = None
    dependencies.set_store_override(store)
    dependencies.set_agent_override(agent)
    api.app.dependency_overrides[get_actor_context] = test_actor_context
    sample_ids = _seed_verified_real_samples(store, "api")
    try:
        yield TestClient(api.app), store, agent
    finally:
        for sample_id in sample_ids:
            store.views.samples.delete_real_sample(sample_id)
        api.app.dependency_overrides.pop(get_actor_context, None)
        dependencies.reset_overrides()
        store.close()


def _create_candidate(store, *, label: str) -> str:
    candidate_id = f"cand-api-{label}-{uuid.uuid4().hex[:10]}"
    store.views.rules.create_rule_candidate(
        {
            "candidate_id": candidate_id,
            "rule_id": "R-PATTERN-PAYMENT-CYCLE",
            "title": f"{label} candidate",
            "action": "narrow",
            "priority": "low",
            "recommendation": f"{label} API integration test",
            "examples": [],
            "status": "open",
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
    )
    return candidate_id


def _start_manual_iteration(client, store, *, label: str) -> dict:
    candidate_id = _create_candidate(store, label=label)
    response = client.post(
        "/iterations",
        json={"candidate_id": candidate_id, "mode": "manual"},
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_shadow_iteration_api_evaluates_without_promoting(postgres_api):
    client, store, _agent = postgres_api
    candidate_id = _create_candidate(store, label="shadow")
    revision_before = store.views.rules.get_rule_runtime_state()["revision"]

    response = client.post(
        "/iterations",
        json={"candidate_id": candidate_id, "mode": "shadow"},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["candidate_id"] == candidate_id
    assert body["mode"] == "shadow"
    assert body["status"] == "evaluated"
    assert body["result"]["quality_gate"]["passed"] is True
    assert "artifacts" not in body
    assert store.views.rules.get_rule_runtime_state()["revision"] == revision_before
    candidate = next(
        item for item in store.views.rules.list_rule_candidates("all")
        if item["candidate_id"] == candidate_id
    )
    assert candidate["status"] == "open"


def test_manual_iteration_api_waits_for_approval(postgres_api):
    client, store, _agent = postgres_api

    body = _start_manual_iteration(client, store, label="manual-wait")

    assert body["mode"] == "manual"
    assert body["status"] == "awaiting_approval"
    detail = client.get(f"/iterations/{body['iteration_id']}")
    assert detail.status_code == 200
    assert [event["event_type"] for event in detail.json()["events"]][-1] == (
        "iteration.awaiting_approval"
    )
    same_actor = client.post(
        f"/iterations/{body['iteration_id']}/approve",
        json={"actor": "claimed-checker"},
    )
    assert same_actor.status_code == 409
    assert "提议者不能审批" in same_actor.json()["detail"]


def test_observation_canary_api_blocks_full_promotion_until_ready(postgres_api):
    client, store, _agent = postgres_api
    run = _start_manual_iteration(client, store, label="canary-gate")

    created = client.post(
        f"/iterations/{run['iteration_id']}/canary",
        json={
            "traffic_percent": 100,
            "min_observations": 2,
            "max_regression_rate": 0.1,
            "max_latency_increase_ms": 100,
        },
    )

    assert created.status_code == 200, created.text
    deployment = created.json()
    assert deployment["status"] == "observing"
    assert "artifacts" not in deployment
    listed = client.get("/canary-deployments")
    assert listed.status_code == 200
    assert deployment["deployment_id"] in {
        item["deployment_id"] for item in listed.json()
    }

    blocked = client.post(
        f"/iterations/{run['iteration_id']}/approve",
        headers={"X-Test-Actor": "checker-canary"},
        json={"actor": "checker-canary"},
    )
    assert blocked.status_code == 409
    assert "Canary" in blocked.json()["detail"]


def test_iteration_approval_api_promotes_candidate_and_runtime(postgres_api):
    client, store, _agent = postgres_api
    run = _start_manual_iteration(client, store, label="approve")

    response = client.post(
        f"/iterations/{run['iteration_id']}/approve",
        json={"actor": "legal-approver"},
        headers={"X-Test-Actor": "checker-1"},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "promoted"
    assert body["approved_by"] == "checker-1"
    assert body["target_version_id"]
    candidate = next(
        item for item in store.views.rules.list_rule_candidates("all")
        if item["candidate_id"] == run["candidate_id"]
    )
    assert candidate["status"] == "accepted"
    assert store.views.rules.get_rule_runtime_state()["active_version_id"] == body["target_version_id"]
    audit_entry = next(
        entry for entry in store.views.audit.list_audit_logs()
        if entry.action == "iteration.approve" and entry.resource_id == run["iteration_id"]
    )
    assert audit_entry.detail["claimed_actor"] == "legal-approver"
    assert audit_entry.detail["actor_id"] == "checker-1"
    assert audit_entry.detail["actor_roles"] == ["system_admin"]


def test_iteration_approval_api_rejects_stale_runtime_revision(postgres_api):
    client, store, _agent = postgres_api
    run = _start_manual_iteration(client, store, label="stale")
    current = store.views.rules.get_rule_runtime_state()
    snapshot = {
        key: value
        for key, value in current.items()
        if key not in {"revision", "active_version_id"}
    }
    changed = store.views.rules.save_rule_runtime_state(
        snapshot,
        expected_revision=current["revision"],
        active_version_id=current.get("active_version_id"),
    )
    assert changed is not None

    response = client.post(
        f"/iterations/{run['iteration_id']}/approve",
        json={"actor": "legal-approver"},
        headers={"X-Test-Actor": "checker-1"},
    )

    assert response.status_code == 409
    assert "revision 已变化" in response.json()["detail"]
    assert store.views.iterations.get_iteration_run(run["iteration_id"])["status"] == "awaiting_approval"
    candidate = next(
        item for item in store.views.rules.list_rule_candidates("all")
        if item["candidate_id"] == run["candidate_id"]
    )
    assert candidate["status"] == "open"


def test_iteration_approval_api_returns_503_and_rolls_back_on_audit_failure(
    postgres_api,
    monkeypatch,
):
    from app.postgres_store import AuditWriteError

    client, store, agent = postgres_api
    run = _start_manual_iteration(client, store, label="audit-failure")
    runtime_before = store.views.rules.get_rule_runtime_state()
    agent_before = agent.rule_engine.snapshot()
    with monkeypatch.context() as patch:
        patch.setattr(
            type(store),
            "_append_audit_with_cursor",
            lambda *_args, **_kwargs: (_ for _ in ()).throw(
                AuditWriteError("injected audit failure")
            ),
        )
        response = client.post(
            f"/iterations/{run['iteration_id']}/approve",
            json={"actor": "legal-approver"},
            headers={"X-Test-Actor": "checker-1"},
        )

    assert response.status_code == 503
    assert "审计" in response.json()["detail"]
    assert store.views.iterations.get_iteration_run(run["iteration_id"])["status"] == "awaiting_approval"
    assert store.views.iterations.list_iteration_approvals(run["iteration_id"]) == []
    assert store.views.rules.get_rule_runtime_state() == runtime_before
    assert agent.rule_engine.snapshot() == agent_before


def test_iteration_rollback_api_restores_baseline(postgres_api, monkeypatch):
    from app.postgres_store import AuditWriteError

    client, store, agent = postgres_api
    baseline_rules = agent.rule_engine.snapshot()["rules"]
    run = _start_manual_iteration(client, store, label="rollback")
    approved = client.post(
        f"/iterations/{run['iteration_id']}/approve",
        json={"actor": "legal-approver"},
        headers={"X-Test-Actor": "checker-1"},
    )
    assert approved.status_code == 200, approved.text
    promoted_version = approved.json()["target_version_id"]

    with monkeypatch.context() as patch:
        patch.setattr(
            type(store),
            "_append_audit_with_cursor",
            lambda *_args, **_kwargs: (_ for _ in ()).throw(
                AuditWriteError("injected rollback audit failure")
            ),
        )
        failed_response = client.post(
            f"/iterations/{run['iteration_id']}/rollback",
            json={"actor": "release-manager", "reason": "canary regression"},
            headers={"X-Test-Actor": "release-manager-1"},
        )

    assert failed_response.status_code == 503
    assert store.views.iterations.get_iteration_run(run["iteration_id"])["status"] == "promoted"
    assert store.views.rules.get_rule_runtime_state()["active_version_id"] == promoted_version
    assert agent.rule_engine.snapshot()["version"] == promoted_version

    response = client.post(
        f"/iterations/{run['iteration_id']}/rollback",
        json={"actor": "release-manager", "reason": "canary regression"},
        headers={"X-Test-Actor": "release-manager-1"},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "rolled_back"
    assert body["rollback_actor"] == "release-manager-1"
    assert body["rollback_reason"] == "canary regression"
    runtime = store.views.rules.get_rule_runtime_state()
    assert runtime["active_version_id"] != promoted_version
    assert runtime["rules"] == baseline_rules
    assert agent.rule_engine.snapshot()["rules"] == baseline_rules
    rollback_audits = [
        entry for entry in store.views.audit.list_audit_logs(limit=500)
        if entry.action == "iteration.rollback"
        and entry.resource_id == run["iteration_id"]
    ]
    assert len(rollback_audits) == 1
    assert rollback_audits[0].actor_id == "release-manager-1"
    assert rollback_audits[0].credential_id == "credential-release-manager-1"


def test_iteration_rollback_rejects_when_a_newer_version_is_active(postgres_api):
    client, store, _agent = postgres_api
    run = _start_manual_iteration(client, store, label="rollback-stale-target")
    approved = client.post(
        f"/iterations/{run['iteration_id']}/approve",
        json={"actor": "legal-approver"},
        headers={"X-Test-Actor": "checker-1"},
    )
    assert approved.status_code == 200, approved.text

    runtime = store.views.rules.get_rule_runtime_state()
    snapshot = {
        key: value
        for key, value in runtime.items()
        if key not in {"revision", "active_version_id"}
    }
    newer_version = f"rules-newer-{uuid.uuid4().hex[:10]}"
    changed = store.views.rules.save_rule_runtime_state(
        snapshot,
        expected_revision=runtime["revision"],
        active_version_id=newer_version,
    )
    assert changed is not None

    response = client.post(
        f"/iterations/{run['iteration_id']}/rollback",
        json={"actor": "release-manager", "reason": "stale rollback attempt"},
        headers={"X-Test-Actor": "release-manager-1"},
    )

    assert response.status_code == 409
    assert "激活版本已不是该迭代版本" in response.json()["detail"]
    assert store.views.iterations.get_iteration_run(run["iteration_id"])["status"] == "promoted"
    assert store.views.rules.get_rule_runtime_state()["active_version_id"] == newer_version
    rollback_audits = [
        entry for entry in store.views.audit.list_audit_logs(limit=500)
        if entry.action == "iteration.rollback"
        and entry.resource_id == run["iteration_id"]
    ]
    assert rollback_audits == []


def test_iteration_api_returns_503_without_postgresql_control_plane():
    from app import api

    client = TestClient(api.app)

    list_response = client.get("/iterations")
    create_response = client.post(
        "/iterations",
        json={"candidate_id": "cand-without-postgres", "mode": "shadow"},
    )
    cycle_response = client.post(
        "/iterations/autonomous-cycle",
        json={"mode": "shadow", "max_candidates": 5},
    )

    assert list_response.status_code == 503
    assert create_response.status_code == 503
    assert cycle_response.status_code == 503
    assert "PostgreSQL" in create_response.json()["detail"]


def test_autonomous_cycle_api_defaults_to_shadow_and_auto_is_fail_closed(
    postgres_api,
    monkeypatch,
):
    from app.services import iterations

    client, _store, _agent = postgres_api
    monkeypatch.setattr(iterations.feedback_service, "rule_improvements", lambda store: [])

    shadow_response = client.post("/iterations/autonomous-cycle", json={})
    auto_response = client.post(
        "/iterations/autonomous-cycle",
        json={"mode": "auto", "max_candidates": 1},
    )

    assert shadow_response.status_code == 200, shadow_response.text
    shadow_body = shadow_response.json()
    assert shadow_body["mode"] == "shadow"
    assert shadow_body["created"] == 0
    assert shadow_body["reused"] == 0
    # The PostgreSQL integration database can retain historical feedback from
    # earlier cases; those records may be counted as skipped but must not start
    # an iteration in this no-eligible-candidate scenario.
    assert shadow_body["skipped"] >= 0
    assert shadow_body["candidates"] == []
    assert shadow_body["iterations"] == []
    assert auto_response.status_code == 409
    assert "未启用" in auto_response.json()["detail"]
