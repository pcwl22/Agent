"""TDD tests for autonomous iteration quality gates."""
from __future__ import annotations

from app.ports.views import attach_aggregate_views

import base64
import os
import uuid
from datetime import datetime, timezone

import pytest
from pydantic import ValidationError as PydanticValidationError
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey


def _configure_rule_artifact_signing(monkeypatch) -> None:
    from app.config import settings

    private_key = Ed25519PrivateKey.generate()
    monkeypatch.setattr(settings, "app_environment", "production")
    monkeypatch.setattr(settings, "rule_artifact_signing_key_id", "rules-test-2026-01")
    monkeypatch.setattr(
        settings,
        "rule_artifact_signing_private_key_base64",
        base64.b64encode(
            private_key.private_bytes(
                serialization.Encoding.Raw,
                serialization.PrivateFormat.Raw,
                serialization.NoEncryption(),
            )
        ).decode("ascii"),
    )
    monkeypatch.setattr(
        settings,
        "rule_artifact_signing_public_key_base64",
        base64.b64encode(
            private_key.public_key().public_bytes(
                serialization.Encoding.Raw,
                serialization.PublicFormat.Raw,
            )
        ).decode("ascii"),
    )


def test_quality_gate_passes_without_regression():
    from app.services.iterations import evaluate_quality_gates

    baseline = {
        "cases": 45,
        "average_recall": 1.0,
        "failed": 2,
        "missed": 0,
        "violations": 0,
        "unexpected": 2,
    }
    candidate = dict(baseline)

    result = evaluate_quality_gates(
        baseline,
        candidate,
        {
            "min_cases": 40,
            "max_recall_drop": 0.0,
            "max_failed_increase": 0,
            "max_missed_increase": 0,
            "max_violations_increase": 0,
            "max_unexpected_increase": 0,
        },
    )

    assert result["passed"] is True
    assert all(gate["passed"] for gate in result["gates"])


def test_quality_gate_blocks_recall_and_violation_regression():
    from app.services.iterations import evaluate_quality_gates

    result = evaluate_quality_gates(
        {"cases": 45, "average_recall": 1.0, "failed": 0, "missed": 0, "violations": 0, "unexpected": 0},
        {"cases": 45, "average_recall": 0.9, "failed": 2, "missed": 1, "violations": 1, "unexpected": 0},
        {"min_cases": 40, "max_recall_drop": 0.0, "max_failed_increase": 0,
         "max_missed_increase": 0, "max_violations_increase": 0,
         "max_unexpected_increase": 0},
    )

    assert result["passed"] is False
    assert {gate["name"] for gate in result["gates"] if not gate["passed"]} >= {
        "average_recall_drop",
        "failed_increase",
        "missed_increase",
        "violations_increase",
    }


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("min_cases", 39),
        ("min_cases", 1_000_001),
        ("max_recall_drop", 0.001),
        ("max_recall_drop", -1.001),
        ("max_failed_increase", 1),
        ("max_missed_increase", 1),
        ("max_violations_increase", 1),
        ("max_unexpected_increase", 1),
        ("max_failed_increase", -1_000_001),
    ],
)
def test_iteration_quality_policy_schema_rejects_weakened_or_unbounded_values(field, value):
    from app.schemas import IterationQualityPolicy

    with pytest.raises(PydanticValidationError):
        IterationQualityPolicy(**{field: value})


def test_iteration_quality_policy_schema_forbids_unknown_fields_and_accepts_stricter_policy():
    from app.schemas import IterationQualityPolicy

    with pytest.raises(PydanticValidationError):
        IterationQualityPolicy(unknown_gate=1)

    policy = IterationQualityPolicy(
        min_cases=50,
        max_recall_drop=-0.01,
        max_failed_increase=-1,
        max_missed_increase=-1,
        max_violations_increase=-1,
        max_unexpected_increase=-1,
    )
    assert policy.min_cases == 50


def test_quality_gate_service_rejects_policy_weaker_than_default():
    from app.services.iterations import IterationError, evaluate_quality_gates

    metrics = {
        "cases": 45,
        "average_recall": 1.0,
        "failed": 0,
        "missed": 0,
        "violations": 0,
        "unexpected": 0,
    }
    with pytest.raises(IterationError, match="不得弱化"):
        evaluate_quality_gates(metrics, metrics, {"min_cases": 1})


@pytest.mark.parametrize("action", ["review", "observe"])
def test_non_deployable_candidate_actions_are_rejected_before_iteration_creation(action):
    from app.services.iterations import IterationError, start_iteration

    class Store:
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            attach_aggregate_views(self)
        def list_rule_candidates(self, status):
            assert status == "all"
            return [
                {
                    "candidate_id": f"cand-{action}",
                    "rule_id": "R-PATTERN-PAYMENT-CYCLE",
                    "title": "需要更多证据",
                    "action": action,
                    "priority": "low",
                    "recommendation": "继续观察",
                    "examples": ["甲方应在收到发票后90日内付款。"],
                    "status": "open",
                    "created_at": datetime.now(timezone.utc).isoformat(),
                }
            ]

        def create_iteration_run(self, run):
            raise AssertionError("non-deployable candidate must not create an iteration")

        def get_iteration_run(self, iteration_id):
            raise AssertionError("must not read an iteration")

        def update_iteration_run_if_status(self, *args, **kwargs):
            raise AssertionError("must not update an iteration")

        def add_iteration_event(self, *args, **kwargs):
            raise AssertionError("must not append an event")

        def promote_iteration_and_candidate(self, *args, **kwargs):
            raise AssertionError("must not promote")

    with pytest.raises(IterationError, match="不能进入规则晋级流程"):
        start_iteration(
            f"cand-{action}",
            mode="manual",
            policy=None,
            agent=object(),
            store=Store(),
        )


def test_approval_rejects_historical_iteration_with_weakened_policy_before_side_effects():
    from app.services.iterations import IterationError, approve_iteration

    class HistoricalWeakStore:
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            attach_aggregate_views(self)
        def create_iteration_run(self):
            raise AssertionError("must not create")

        def update_iteration_run_if_status(self):
            raise AssertionError("must not update")

        def add_iteration_event(self):
            raise AssertionError("must not append")

        def promote_iteration_and_candidate(self):
            raise AssertionError("must not promote")

        def get_iteration_run(self, iteration_id):
            assert iteration_id == "iter-weak-history"
            return {
                "iteration_id": iteration_id,
                "status": "awaiting_approval",
                "proposer_actor": "maker",
                "policy": {"min_cases": 1},
            }

    with pytest.raises(IterationError, match="不得弱化"):
        approve_iteration(
            "iter-weak-history",
            actor="checker",
            agent=object(),
            store=HistoricalWeakStore(),
        )


@pytest.fixture
def postgres_store():
    database_url = os.getenv("TEST_DATABASE_URL")
    if not database_url:
        pytest.skip("Set TEST_DATABASE_URL to run iteration service integration tests")
    from app.postgres_store import PostgresStore

    from app.services.real_sample_labels import real_sample_label_fingerprint

    store = PostgresStore(database_url)
    text = "甲方应在收到发票后90日内付款。"
    rule_id = "R-PATTERN-PAYMENT-CYCLE"
    created_at = datetime.now(timezone.utc).isoformat()
    sample_ids: list[str] = []
    for index in range(40):
        sample_id = f"real-service-{uuid.uuid4().hex[:10]}-{index:02d}"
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
    try:
        yield store
    finally:
        for sample_id in sample_ids:
            store.views.samples.delete_real_sample(sample_id)
        store.close()


def test_shadow_iteration_does_not_mutate_production_runtime(postgres_store):
    from app.agent import ContractReviewAgent
    from app.services.iterations import start_iteration

    agent = ContractReviewAgent()
    base_snapshot = agent.rule_engine.snapshot()
    current = postgres_store.views.rules.get_rule_runtime_state()
    expected_revision = current["revision"] if current else 0
    saved = postgres_store.views.rules.save_rule_runtime_state(
        base_snapshot,
        expected_revision=expected_revision,
        active_version_id=None,
    )
    assert saved is not None
    agent.rule_engine._shared_revision = None
    before = agent.rule_engine.snapshot()
    candidate_id = f"cand-shadow-{uuid.uuid4().hex[:10]}"
    postgres_store.views.rules.create_rule_candidate(
        {
            "candidate_id": candidate_id,
            "rule_id": "R-PATTERN-PAYMENT-CYCLE",
            "title": "shadow candidate",
            "action": "narrow",
            "priority": "low",
            "recommendation": "shadow only",
            "examples": [],
            "status": "open",
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
    )

    run = start_iteration(
        candidate_id,
        mode="shadow",
        policy=None,
        agent=agent,
        store=postgres_store,
    )

    assert run["status"] == "evaluated"
    assert run["result"]["quality_gate"]["passed"] is True
    assert agent.rule_engine.snapshot() == before
    candidate = next(
        item for item in postgres_store.views.rules.list_rule_candidates("all")
        if item["candidate_id"] == candidate_id
    )
    assert candidate["status"] == "open"


def test_manual_iteration_requires_approval_then_promotes_atomically(
    postgres_store,
    monkeypatch,
):
    from app.agent import ContractReviewAgent
    from app.services.iterations import IterationError, approve_iteration, start_iteration

    agent = ContractReviewAgent()
    base_snapshot = agent.rule_engine.snapshot()
    current = postgres_store.views.rules.get_rule_runtime_state()
    saved = postgres_store.views.rules.save_rule_runtime_state(
        base_snapshot,
        expected_revision=current["revision"] if current else 0,
        active_version_id=None,
    )
    assert saved is not None
    agent.rule_engine._shared_revision = None
    candidate_id = f"cand-manual-{uuid.uuid4().hex[:10]}"
    postgres_store.views.rules.create_rule_candidate(
        {
            "candidate_id": candidate_id,
            "rule_id": "R-PATTERN-PAYMENT-CYCLE",
            "title": "manual candidate",
            "action": "narrow",
            "priority": "low",
            "recommendation": "manual approval",
            "examples": [],
            "status": "open",
            "created_by": "rule-maker",
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
    )
    run = start_iteration(
        candidate_id,
        mode="manual",
        policy=None,
        proposer_actor="rule-maker",
        agent=agent,
        store=postgres_store,
    )
    assert run["status"] == "awaiting_approval"
    assert run["proposer_actor"] == "rule-maker"

    with pytest.raises(IterationError, match="提议者不能审批"):
        approve_iteration(
            run["iteration_id"],
            actor="rule-maker",
            agent=agent,
            store=postgres_store,
        )

    from app.config import settings

    monkeypatch.setattr(settings, "app_environment", "production")
    monkeypatch.setattr(settings, "rule_artifact_signing_key_id", "")
    monkeypatch.setattr(settings, "rule_artifact_signing_private_key_base64", "")
    monkeypatch.setattr(settings, "rule_artifact_signing_public_key_base64", "")
    with pytest.raises(IterationError, match="签名失败.*production"):
        approve_iteration(
            run["iteration_id"],
            actor="legal-approver",
            agent=agent,
            store=postgres_store,
        )
    assert postgres_store.views.iterations.get_iteration_run(run["iteration_id"])["status"] == "awaiting_approval"

    _configure_rule_artifact_signing(monkeypatch)

    promoted = approve_iteration(
        run["iteration_id"],
        actor="legal-approver",
        agent=agent,
        store=postgres_store,
    )

    assert promoted["status"] == "promoted"
    assert promoted["approved_by"] == "legal-approver"
    assert promoted["artifact_signature_status"] == "signed"
    assert promoted["artifact_key_id"] == "rules-test-2026-01"
    assert len(promoted["artifact_manifest_sha256"]) == 64
    assert len(run["result"]["evaluation_artifact_sha256"]) == 64
    promoted_version = postgres_store.views.rules.get_rule_version_record(promoted["target_version_id"])
    assert promoted_version["artifact_attestation"]["status"] == "signed"
    assert (
        promoted_version["artifact_attestation"]["manifest_sha256"]
        == promoted["artifact_manifest_sha256"]
    )
    approvals = postgres_store.views.iterations.list_iteration_approvals(run["iteration_id"])
    assert approvals[-1]["actor_id"] == "legal-approver"
    assert approvals[-1]["artifact_sha256"] == run["result"]["artifact_sha256"]
    with pytest.raises(IterationError, match="不可审批"):
        approve_iteration(
            run["iteration_id"],
            actor="legal-approver",
            agent=agent,
            store=postgres_store,
        )

    from app.services.iterations import rollback_iteration
    from app.postgres_store import AuditWriteError

    promoted_runtime = postgres_store.views.rules.get_rule_runtime_state()
    promoted_run = postgres_store.views.iterations.get_iteration_run(run["iteration_id"])
    promoted_agent_snapshot = agent.rule_engine.snapshot()
    audit_chain_before_failure = postgres_store.views.audit.verify_audit_chain()
    with postgres_store._connect() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM rule_versions")
            version_count = cur.fetchone()[0]

    with monkeypatch.context() as patch:
        patch.setattr(
            postgres_store,
            "_append_audit_with_cursor",
            lambda *_args, **_kwargs: (_ for _ in ()).throw(
                AuditWriteError("injected rollback audit failure")
            ),
        )
        with pytest.raises(AuditWriteError, match="injected rollback audit failure"):
            rollback_iteration(
                run["iteration_id"],
                actor="release-manager",
                credential_id="credential-release-manager",
                reason="canary regression",
                agent=agent,
                store=postgres_store,
            )

    assert postgres_store.views.iterations.get_iteration_run(run["iteration_id"]) == promoted_run
    assert postgres_store.views.rules.get_rule_runtime_state() == promoted_runtime
    assert postgres_store.views.iterations.list_iteration_approvals(run["iteration_id"]) == approvals
    assert agent.rule_engine.snapshot() == promoted_agent_snapshot
    assert postgres_store.views.audit.verify_audit_chain() == audit_chain_before_failure
    with postgres_store._connect() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM rule_versions")
            assert cur.fetchone()[0] == version_count

    rolled_back = rollback_iteration(
        run["iteration_id"],
        actor="release-manager",
        credential_id="credential-release-manager",
        reason="canary regression",
        agent=agent,
        store=postgres_store,
    )
    assert rolled_back["status"] == "rolled_back"
    assert rolled_back["rollback_reason"] == "canary regression"
    assert rolled_back["rollback_artifact_signature_status"] == "signed"
    assert len(rolled_back["rollback_artifact_manifest_sha256"]) == 64
    assert agent.rule_engine.snapshot()["rules"] == base_snapshot["rules"]
    rollback_audits = [
        entry for entry in postgres_store.views.audit.list_audit_logs(limit=500)
        if entry.action == "iteration.rollback"
        and entry.resource_id == run["iteration_id"]
    ]
    assert len(rollback_audits) == 1
    rollback_audit = rollback_audits[0]
    assert rollback_audit.actor_id == "release-manager"
    assert rollback_audit.credential_id == "credential-release-manager"
    assert rollback_audit.detail["reason"] == "canary regression"
    assert postgres_store.views.audit.verify_audit_chain()["valid"] is True
