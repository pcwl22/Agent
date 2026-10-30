"""TDD contracts for observation-only canary execution."""
from __future__ import annotations

from app.ports.views import attach_aggregate_views

from copy import deepcopy
from types import SimpleNamespace

import pytest

from app.agent import ContractReviewAgent
from app.models import (
    Clause,
    Evidence,
    Finding,
    FindingType,
    PipelineStatus,
    ReviewReport,
    RiskLevel,
    SourceType,
    TraceStep,
)
from app.services.exceptions import ConflictError


def test_stable_canary_routing_is_repeatable_and_honors_boundaries():
    from app.services.canary import stable_canary_selected

    first = stable_canary_selected("dep-1", "source-abc", 17.5)
    assert stable_canary_selected("dep-1", "source-abc", 17.5) is first
    assert stable_canary_selected("dep-1", "source-abc", 0) is False
    assert stable_canary_selected("dep-1", "source-abc", 100) is True


def test_observation_records_diff_without_mutating_user_report():
    from app.services.canary import observe_report

    agent = ContractReviewAgent()
    candidate_snapshot = agent.rule_engine.snapshot()
    candidate_snapshot["rules"] = []
    deployment = {
        "deployment_id": "dep-observe",
        "iteration_id": "iter-observe",
        "status": "observing",
        "traffic_percent": 100.0,
        "min_observations": 2,
        "max_regression_rate": 0.0,
        "max_latency_increase_ms": 1000.0,
        "artifacts": {"candidate_snapshot": candidate_snapshot},
    }

    class Store:
        def __init__(self):
            self.observations = []
            attach_aggregate_views(self)

        def list_active_canary_deployments(self):
            return [deployment]

        def record_shadow_observation(self, deployment_id, observation):
            self.observations.append((deployment_id, observation))
            return {"recorded": True, "deployment": deployment}

    store = Store()
    finding = Finding(
        id="f-001",
        finding_type=FindingType.RISKY_CLAUSE,
        risk_level=RiskLevel.HIGH,
        title="baseline risk",
        detail="baseline detail",
        suggestion="baseline suggestion",
        clause_id="c-001",
        evidence=Evidence(source_type=SourceType.RULE, rule_id="R-BASELINE"),
    )
    report = ReviewReport(
        report_id="rpt-observe",
        contract_name="observe.txt",
        source_sha256="a" * 64,
        full_text="付款条款。",
        clauses=[Clause(id="c-001", index=0, text="付款条款。")],
        findings=[finding],
        pipeline_status=PipelineStatus.COMPLETE,
        rule_engine_executed=True,
        trace=[TraceStep(step="rule_engine", detail="baseline", duration_ms=3.0)],
    )
    before = deepcopy(report.model_dump(mode="json"))

    observe_report(report=report, agent=agent, store=store)

    assert report.model_dump(mode="json") == before
    assert len(store.observations) == 1
    deployment_id, observation = store.observations[0]
    assert deployment_id == "dep-observe"
    assert observation["baseline_finding_count"] == 1
    assert observation["candidate_finding_count"] == 0
    assert observation["removed_findings"][0]["rule_id"] == "R-BASELINE"
    assert observation["regression"] is True
    assert observation["candidate_latency_ms"] >= 0


def test_observation_store_outage_never_changes_or_fails_user_report():
    from app.services.canary import observe_report

    agent = ContractReviewAgent()
    report = ReviewReport(
        report_id="rpt-outage",
        contract_name="outage.txt",
        pipeline_status=PipelineStatus.COMPLETE,
        rule_engine_executed=True,
        full_text="正文",
    )
    before = report.model_dump(mode="json")

    store = SimpleNamespace(
        list_active_canary_deployments=lambda: (_ for _ in ()).throw(
            RuntimeError("database unavailable")
        ),
        record_shadow_observation=lambda *_args: None,
    )
    attach_aggregate_views(store)

    observe_report(report=report, agent=agent, store=store)

    assert report.model_dump(mode="json") == before


def test_degraded_report_is_not_used_as_canary_baseline():
    from app.services.canary import observe_report

    class Store:
        def __init__(self):
            self.list_called = False
            attach_aggregate_views(self)

        def list_active_canary_deployments(self):
            self.list_called = True
            return []

        def record_shadow_observation(self, deployment_id, observation):
            raise AssertionError("degraded report must not be observed")

    store = Store()
    report = ReviewReport(
        report_id="rpt-degraded",
        contract_name="degraded.txt",
        full_text="付款条款",
        pipeline_status=PipelineStatus.DEGRADED,
        degraded_steps=["rule_engine"],
        error_codes=["RULE_ENGINE_FAILED"],
        rule_engine_executed=False,
    )

    observe_report(report=report, agent=ContractReviewAgent(), store=store)

    assert store.list_called is False


@pytest.mark.parametrize("status", ["observing", "rollback_recommended"])
def test_non_ready_canary_blocks_full_promotion(status):
    from app.services.canary import CanaryError, require_canary_promotion_ready

    store = SimpleNamespace(
        get_iteration_canary_gate=lambda _iteration_id: {
            "has_canary": True,
            "passed": False,
            "statuses": [status],
        }
    )
    attach_aggregate_views(store)

    with pytest.raises(CanaryError, match="Canary"):
        require_canary_promotion_ready("iter-blocked", store)


def test_canary_store_conflict_is_exposed_as_domain_conflict():
    from app.services.canary import CanaryError, create_canary_deployment

    snapshot = ContractReviewAgent().rule_engine.snapshot()
    import hashlib
    import json

    digest = hashlib.sha256(
        json.dumps(snapshot, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    run = {
        "status": "evaluated",
        "result": {"quality_gate": {"passed": True}, "artifact_sha256": digest},
        "artifacts": {"candidate_snapshot": snapshot},
    }

    class Store:
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            attach_aggregate_views(self)
        def get_iteration_run(self, _iteration_id):
            return run

        def list_canary_deployments(self, limit=500):
            return []

        def create_canary_deployment(self, _deployment):
            raise ConflictError("该迭代已有活动 Canary")

    with pytest.raises(CanaryError, match="已有活动 Canary"):
        create_canary_deployment(
            "iter-conflict",
            traffic_percent=10,
            min_observations=3,
            max_regression_rate=0.1,
            max_latency_increase_ms=100,
            actor="release-manager",
            store=Store(),
        )


def test_canary_creation_prefers_atomic_deployment_event_and_audit_write():
    from app.services.canary import create_canary_deployment

    snapshot = ContractReviewAgent().rule_engine.snapshot()
    import hashlib
    import json

    digest = hashlib.sha256(
        json.dumps(snapshot, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    run = {
        "status": "evaluated",
        "result": {"quality_gate": {"passed": True}, "artifact_sha256": digest},
        "artifacts": {"candidate_snapshot": snapshot},
    }

    class Store:
        def __init__(self):
            self.atomic_call = None
            attach_aggregate_views(self)

        def get_iteration_run(self, _iteration_id):
            return run

        def create_canary_deployment_with_event_and_audit(
            self,
            deployment,
            event_type,
            event_detail,
            audit,
        ):
            self.atomic_call = (deployment, event_type, event_detail, audit)
            return deployment

        def create_canary_deployment(self, _deployment):
            raise AssertionError("atomic store capability must be preferred")

        def add_iteration_event(self, *_args):
            raise AssertionError("atomic store capability must include the event")

    store = Store()
    created = create_canary_deployment(
        "iter-atomic",
        traffic_percent=10,
        min_observations=3,
        max_regression_rate=0.1,
        max_latency_increase_ms=100,
        actor="release-manager",
        store=store,
    )

    assert created["iteration_id"] == "iter-atomic"
    assert store.atomic_call is not None
    deployment, event_type, event_detail, audit = store.atomic_call
    assert event_type == "iteration.canary.created"
    assert event_detail["deployment_id"] == deployment["deployment_id"]
    assert audit["action"] == "canary.create"
    assert audit["resource_id"] == deployment["deployment_id"]
