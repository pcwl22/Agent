"""Tests for rule application services."""
from __future__ import annotations

import pytest

from app.agent import ContractReviewAgent
from app.config import settings
from app.models import ReviewPerspective
from app.schemas import RuleTestRequest, RuleUpdate
from app.services import rules as rule_service
from app.services.exceptions import ConflictError, NotFoundError, ValidationError
from app.storage import InMemoryStore
from app.rule_artifacts import build_rule_artifact_manifest, create_rule_artifact_attestation


def test_rule_service_tests_runtime_rules_and_audits():
    agent = ContractReviewAgent()
    store = InMemoryStore()

    findings = rule_service.test_rules(
        RuleTestRequest(
            text="甲方应在收到发票后90日内付款。",
            contract_type="technical_service",
                review_perspective=ReviewPerspective.NEUTRAL,
        ),
        agent,
        store,
    )

    assert any(finding.evidence.rule_id == "R-PATTERN-PAYMENT-CYCLE" for finding in findings)
    assert store.views.audit.list_audit_logs()[0].action == "rule.test"


def test_rule_service_rejects_unknown_contract_type():
    agent = ContractReviewAgent()
    store = InMemoryStore()

    with pytest.raises(ValidationError, match="未知合同类型"):
        rule_service.test_rules(
            RuleTestRequest(text="测试文本", contract_type="unknown"),
            agent,
            store,
        )


def test_rule_service_update_missing_rule_raises_not_found():
    agent = ContractReviewAgent()
    store = InMemoryStore()

    with pytest.raises(NotFoundError, match="规则不存在"):
        rule_service.update_rule(
            "missing-rule",
            RuleUpdate(enabled=False),
            agent,
            store,
        )


def test_rule_service_refreshes_runtime_rules_from_shared_store():
    agent = ContractReviewAgent()
    snapshot = agent.rule_engine.snapshot()
    snapshot["version"] = "rules-shared"
    target_id = snapshot["rules"][0]["id"]
    snapshot["rules"][0]["enabled"] = False

    class SharedRuleStore(InMemoryStore):
        def get_rule_runtime_state(self):
            return dict(snapshot, revision=7, active_version_id="rules-shared")

        def get_rule_version_record(self, version_id):
            manifest = build_rule_artifact_manifest(
                snapshot=snapshot,
                version_id=version_id,
                parent_version_id=None,
                base_revision=6,
                iteration_id=None,
                evaluation_artifact_sha256=None,
            )
            return {
                "version_id": version_id,
                "snapshot": snapshot,
                "parent_version_id": None,
                "base_revision": 6,
                "iteration_id": None,
                "evaluation_artifact_sha256": None,
                "artifact_attestation": create_rule_artifact_attestation(manifest),
            }

    items = rule_service.list_rules(agent, SharedRuleStore())

    target = next(item for item in items if item.id == target_id)
    assert target.enabled is False
    assert agent.rule_engine.version == snapshot["version"]


def test_rule_service_rejects_non_legacy_active_version_without_attestation():
    agent = ContractReviewAgent()
    original = agent.rule_engine.snapshot()

    class UntrustedRuleStore(InMemoryStore):
        def get_rule_runtime_state(self):
            changed = dict(original)
            changed["version"] = "rules-untrusted"
            changed["rules"] = [dict(rule) for rule in original["rules"]]
            changed["rules"][0]["enabled"] = not changed["rules"][0].get("enabled", True)
            return dict(changed, revision=9, active_version_id="rules-untrusted")

        def get_rule_version_record(self, version_id):
            return None

    with pytest.raises(ConflictError, match="激活规则版本不存在"):
        rule_service.sync_rule_state(agent, UntrustedRuleStore())

    assert agent.rule_engine.snapshot() == original


def test_persistent_rule_update_never_exposes_uncommitted_live_snapshot():
    agent = ContractReviewAgent()
    original = agent.rule_engine.snapshot()
    target_id = original["rules"][0]["id"]

    class Store(InMemoryStore):
        def __init__(self):
            super().__init__()
            self.state = dict(original, revision=1, active_version_id=None)

        def get_rule_runtime_state(self):
            return dict(self.state)

        def save_rule_runtime_state(self, snapshot, expected_revision, active_version_id=None):
            assert agent.rule_engine.snapshot() == original
            assert expected_revision == 1
            self.state = dict(snapshot, revision=2, active_version_id=active_version_id)
            return dict(self.state)

    store = Store()

    updated = rule_service.update_rule(
        target_id,
        RuleUpdate(enabled=False),
        agent,
        store,
    )

    assert updated.enabled is False
    assert next(item for item in agent.rule_engine.list_rules() if item["id"] == target_id)[
        "enabled"
    ] is False
    assert agent.rule_engine.capture_execution_snapshot().revision == 2


def test_sync_rule_state_short_circuits_when_revision_unchanged():
    # 热路径优化契约:revision 未变化时只做一次轻量 revision 读取,
    # 不再全量拉取快照 + Ed25519 验签(每次 /review、每个任务都走 sync)。
    agent = ContractReviewAgent()

    class CountingStore(InMemoryStore):
        def __init__(self):
            super().__init__()
            self.state = None
            self.full_reads = 0
            self.peeks = 0

        def get_rule_runtime_revision(self, scope="default"):
            self.peeks += 1
            return int(self.state["revision"]) if self.state else None

        def get_rule_runtime_state(self):
            self.full_reads += 1
            return dict(self.state) if self.state else None

        def save_rule_runtime_state(self, snapshot, *, expected_revision, active_version_id=None):
            self.state = dict(snapshot, revision=1, active_version_id=active_version_id)
            return dict(self.state)

    store = CountingStore()

    first = rule_service.sync_rule_state(agent, store)
    assert first == 1
    full_reads_after_first = store.full_reads

    second = rule_service.sync_rule_state(agent, store)
    assert second == 1
    assert store.full_reads == full_reads_after_first  # 未变化不再全量拉取
    assert store.peeks >= 1

    # force=True 仍然走全量同步
    rule_service.sync_rule_state(agent, store, force=True)
    assert store.full_reads == full_reads_after_first + 1


def test_sync_rule_state_read_only_mode_does_not_initialize_state():
    agent = ContractReviewAgent()

    class EmptyStore(InMemoryStore):
        def __init__(self):
            super().__init__()
            self.writes = 0

        def get_rule_runtime_state(self):
            return None

        def save_rule_runtime_state(self, snapshot, *, expected_revision, active_version_id=None):
            self.writes += 1
            return dict(snapshot, revision=1, active_version_id=active_version_id)

    store = EmptyStore()
    revision = rule_service.sync_rule_state(agent, store, allow_initialize=False)

    assert store.writes == 0
    assert revision == 0


def test_production_missing_runtime_requires_signed_baseline(monkeypatch):
    monkeypatch.setattr(settings, "app_environment", "production")
    agent = ContractReviewAgent()

    class EmptyStore(InMemoryStore):
        def __init__(self):
            super().__init__()
            self.writes = 0

        def get_rule_runtime_state(self):
            return None

        def save_rule_runtime_state(self, *args, **kwargs):
            self.writes += 1

    store = EmptyStore()

    with pytest.raises(ConflictError, match="签名基线"):
        rule_service.sync_rule_state(agent, store)

    assert store.writes == 0


def test_production_rejects_legacy_runtime_without_active_version(monkeypatch):
    monkeypatch.setattr(settings, "app_environment", "production")
    agent = ContractReviewAgent()
    snapshot = agent.rule_engine.snapshot()

    class LegacyStore(InMemoryStore):
        def get_rule_runtime_state(self):
            return dict(snapshot, revision=4, active_version_id=None)

    with pytest.raises(ConflictError, match="legacy"):
        rule_service.sync_rule_state(agent, LegacyStore())
