"""PostgreSQL integration tests for observation-canary state and RLS."""
from __future__ import annotations

import os
import uuid
from datetime import datetime, timezone

import pytest


@pytest.fixture
def root_store():
    database_url = os.getenv("TEST_DATABASE_URL")
    if not database_url:
        pytest.skip("Set TEST_DATABASE_URL to run PostgreSQL canary tests")
    from app.postgres_store import PostgresStore

    value = PostgresStore(database_url)
    try:
        yield value
    finally:
        value.close()


def _iteration(iteration_id: str) -> dict:
    now = datetime.now(timezone.utc).isoformat()
    return {
        "iteration_id": iteration_id,
        "candidate_id": f"cand-{iteration_id}",
        "mode": "shadow",
        "status": "evaluated",
        "baseline_revision": 1,
        "policy": {},
        "result": {"quality_gate": {"passed": True}, "artifact_sha256": "test"},
        "artifacts": {"candidate_snapshot": {"rules": []}},
        "created_at": now,
        "updated_at": now,
    }


def _deployment(deployment_id: str, iteration_id: str, *, min_observations: int = 2) -> dict:
    now = datetime.now(timezone.utc).isoformat()
    return {
        "deployment_id": deployment_id,
        "iteration_id": iteration_id,
        "deployment_type": "observation_canary",
        "status": "observing",
        "traffic_percent": 100.0,
        "min_observations": min_observations,
        "max_regression_rate": 0.4,
        "max_latency_increase_ms": 50.0,
        "observation_count": 0,
        "regression_count": 0,
        "failure_count": 0,
        "regression_rate": 0.0,
        "artifacts": {"candidate_snapshot": {"rules": []}},
        "created_at": now,
        "updated_at": now,
    }


def _observation(report_id: str, route: str, *, regression: bool) -> dict:
    return {
        "report_id": report_id,
        "routing_key_hash": route,
        "baseline_finding_count": 1,
        "candidate_finding_count": 0 if regression else 1,
        "added_findings": [],
        "removed_findings": [{"rule_id": "R-1"}] if regression else [],
        "baseline_latency_ms": 1.0,
        "candidate_latency_ms": 2.0,
        "latency_delta_ms": 1.0,
        "regression": regression,
        "error_code": None,
        "detail": {},
    }


def test_canary_tables_force_rls_and_runtime_role_has_least_privilege(root_store):
    import psycopg

    with psycopg.connect(root_store.database_url) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT relname, relrowsecurity, relforcerowsecurity
                FROM pg_class
                WHERE relnamespace = 'public'::regnamespace
                  AND relname IN ('deployments', 'shadow_observations')
                ORDER BY relname
                """
            )
            assert cur.fetchall() == [
                ("deployments", True, True),
                ("shadow_observations", True, True),
            ]
            cur.execute(
                "SELECT has_table_privilege(" 
                "'contract_agent_runtime', 'deployments', 'SELECT,INSERT,UPDATE')"
            )
            assert cur.fetchone()[0] is True
            cur.execute(
                "SELECT has_table_privilege("
                "'contract_agent_runtime', 'deployments', 'DELETE')"
            )
            assert cur.fetchone()[0] is False
            cur.execute(
                "SELECT has_function_privilege("
                "'contract_agent_runtime', "
                "'delete_iteration_canary_records(text)', 'EXECUTE')"
            )
            assert cur.fetchone()[0] is True
            cur.execute(
                "SELECT has_table_privilege(" 
                "'contract_agent_runtime', 'shadow_observations', 'SELECT,INSERT')"
            )
            assert cur.fetchone()[0] is True
            cur.execute(
                "SELECT has_table_privilege(" 
                "'contract_agent_runtime', 'shadow_observations', 'UPDATE,DELETE')"
            )
            assert cur.fetchone()[0] is False


def test_regression_threshold_recommends_rollback_and_emits_iteration_event(root_store):
    suffix = uuid.uuid4().hex[:12]
    iteration_id = f"iter-canary-threshold-{suffix}"
    deployment_id = f"dep-canary-threshold-{suffix}"
    root_store.views.iterations.create_iteration_run(_iteration(iteration_id))
    root_store.views.canary.create_canary_deployment(_deployment(deployment_id, iteration_id))

    first = root_store.views.canary.record_shadow_observation(
        deployment_id,
        _observation(f"rpt-1-{suffix}", f"route-1-{suffix}", regression=True),
    )
    second = root_store.views.canary.record_shadow_observation(
        deployment_id,
        _observation(f"rpt-2-{suffix}", f"route-2-{suffix}", regression=True),
    )

    assert first["deployment"]["status"] == "observing"
    assert second["deployment"]["status"] == "rollback_recommended"
    assert second["deployment"]["regression_rate"] == 1.0
    events = root_store.views.iterations.list_iteration_events(iteration_id)
    assert events[-1]["event_type"] == "iteration.canary.rollback_recommended"
    gate = root_store.views.canary.get_iteration_canary_gate(iteration_id)
    assert gate == {
        "has_canary": True,
        "passed": False,
        "statuses": ["rollback_recommended"],
    }


def test_canary_creation_rolls_back_deployment_and_event_when_audit_fails(
    root_store,
    monkeypatch,
):
    from app.postgres_store import AuditWriteError

    suffix = uuid.uuid4().hex[:12]
    iteration_id = f"iter-canary-atomic-{suffix}"
    deployment_id = f"dep-canary-atomic-{suffix}"
    root_store.views.iterations.create_iteration_run(_iteration(iteration_id))

    def fail_audit(_cur, _audit):
        raise AuditWriteError("forced audit failure")

    monkeypatch.setattr(root_store, "_append_audit_record_with_cursor", fail_audit)

    with pytest.raises(AuditWriteError, match="forced audit failure"):
        root_store.views.canary.create_canary_deployment_with_event_and_audit(
            _deployment(deployment_id, iteration_id),
            "iteration.canary.created",
            {"deployment_id": deployment_id},
            {
                "action": "canary.create",
                "resource_type": "deployment",
                "resource_id": deployment_id,
                "detail": {},
                "actor_id": "release-manager",
                "credential_id": "credential-release-manager",
            },
        )

    assert root_store.views.canary.get_canary_deployment(deployment_id) is None
    assert root_store.views.iterations.list_iteration_events(iteration_id) == []


def test_canary_deployments_and_observations_are_tenant_isolated(root_store):
    import psycopg

    suffix = uuid.uuid4().hex[:10]
    tenant_a_id = f"canary-tenant-a-{suffix}"
    tenant_b_id = f"canary-tenant-b-{suffix}"
    for tenant_id in (tenant_a_id, tenant_b_id):
        with psycopg.connect(root_store.database_url) as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT set_config('app.tenant_id', %s, true)", (tenant_id,))
                cur.execute(
                    "INSERT INTO tenants (tenant_id, display_name) VALUES (%s, %s)",
                    (tenant_id, tenant_id),
                )
    tenant_a = root_store.for_tenant(tenant_a_id)
    tenant_b = root_store.for_tenant(tenant_b_id)
    iteration_a = f"iter-canary-a-{suffix}"
    iteration_b = f"iter-canary-b-{suffix}"
    deployment_a = f"dep-canary-a-{suffix}"
    deployment_b = f"dep-canary-b-{suffix}"
    try:
        tenant_a.views.iterations.create_iteration_run(_iteration(iteration_a))
        tenant_b.views.iterations.create_iteration_run(_iteration(iteration_b))
        tenant_a.views.canary.create_canary_deployment(_deployment(deployment_a, iteration_a))
        tenant_b.views.canary.create_canary_deployment(_deployment(deployment_b, iteration_b))
        tenant_a.views.canary.record_shadow_observation(
            deployment_a,
            _observation(f"rpt-a-{suffix}", f"route-a-{suffix}", regression=False),
        )

        assert {item["deployment_id"] for item in tenant_a.views.canary.list_canary_deployments()} == {
            deployment_a
        }
        assert {item["deployment_id"] for item in tenant_b.views.canary.list_canary_deployments()} == {
            deployment_b
        }
        assert len(tenant_a.views.canary.list_shadow_observations(deployment_a)) == 1
        assert tenant_b.views.canary.list_shadow_observations(deployment_a) == []
        assert tenant_b.views.canary.get_canary_deployment(deployment_a) is None
    finally:
        tenant_a.close()
        tenant_b.close()
