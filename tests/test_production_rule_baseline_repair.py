from __future__ import annotations

from app.ports.views import attach_aggregate_views

import base64
import json
import os
import sys
import uuid
from copy import deepcopy
from types import SimpleNamespace

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from app.services.rule_baseline_repair import (
    RuleBaselineRepairError,
    prepare_rule_baseline_repair,
    repair_rule_baseline,
)


def _signing_config():
    private_key = Ed25519PrivateKey.generate()
    return SimpleNamespace(
        is_production=True,
        rule_artifact_signing_key_id="rules-prod-test",
        rule_artifact_signing_private_key_base64=base64.b64encode(
            private_key.private_bytes(
                serialization.Encoding.Raw,
                serialization.PrivateFormat.Raw,
                serialization.NoEncryption(),
            )
        ).decode("ascii"),
        rule_artifact_signing_public_key_base64=base64.b64encode(
            private_key.public_key().public_bytes(
                serialization.Encoding.Raw,
                serialization.PublicFormat.Raw,
            )
        ).decode("ascii"),
        rule_artifact_signing_private_key_file="",
        rule_artifact_signing_public_key_file="",
    )


class _Agent:
    def __init__(self, rules: list[dict]):
        self.rule_engine = SimpleNamespace(
            snapshot=lambda: {
                "version": "yaml-v5",
                "contract_type": "general_commercial",
                "aliases": {},
                "rules": deepcopy(rules),
            }
        )


class _Store:
    def __init__(self):
        self.state = {
            "revision": 7,
            "active_version_id": "rules-legacy-unsigned",
            "version": "rules-legacy-unsigned",
            "contract_type": "general_commercial",
            "aliases": {},
            "rules": [],
        }
        self.versions = {
            "rules-legacy-unsigned": {
                "version_id": "rules-legacy-unsigned",
                "artifact_attestation": {"status": "unsigned"},
            }
        }
        self.writes = 0
        self.audit_valid = True
        attach_aggregate_views(self)

    def get_rule_runtime_state(self):
        return deepcopy(self.state)

    def get_rule_version_record(self, version_id: str):
        value = self.versions.get(version_id)
        return deepcopy(value) if value else None

    def save_rule_version_and_activate_with_audit(
        self, version, snapshot, *, expected_revision, **_kwargs
    ):
        if expected_revision != self.state["revision"]:
            return None
        self.writes += 1
        self.versions[version["version_id"]] = deepcopy(version)
        self.state = deepcopy(snapshot)
        self.state["revision"] = expected_revision + 1
        self.state["active_version_id"] = version["version_id"]
        return {
            "revision": self.state["revision"],
            "active_version_id": version["version_id"],
        }

    def verify_audit_chain(self):
        return {"valid": self.audit_valid, "entries": self.writes}


class _ViewOnlyStore:
    """Match PostgreSQL's private implementations and public aggregate views."""

    __init__ = _Store.__init__
    _get_rule_runtime_state = _Store.get_rule_runtime_state
    _get_rule_version_record = _Store.get_rule_version_record
    _save_rule_version_and_activate_with_audit = _Store.save_rule_version_and_activate_with_audit
    _verify_audit_chain = _Store.verify_audit_chain


def _rules(count: int = 40) -> list[dict]:
    return [{"id": f"CN-{index:03d}", "enabled": True} for index in range(count)]


@pytest.mark.parametrize("store_type", [_Store, _ViewOnlyStore])
def test_prepare_is_read_only_and_reports_unsigned_empty_runtime(store_type):
    store = store_type()

    plan = prepare_rule_baseline_repair(
        _Agent(_rules()), store, config=_signing_config(), expected_rule_count=40
    )

    assert store.writes == 0
    assert plan.repair_required is True
    assert plan.current_revision == 7
    assert plan.current_active_version_id == "rules-legacy-unsigned"
    assert plan.current_rule_count == 0
    assert plan.current_artifact_status == "unsigned"
    assert plan.candidate_rule_count == 40
    assert plan.candidate_artifact_status == "signed"
    assert plan.candidate_key_id == "rules-prod-test"


@pytest.mark.parametrize(
    ("rules", "message"),
    [
        (_rules(39), "exactly 40"),
        (_rules(39) + [{"id": "CN-040", "enabled": False}], "enabled"),
    ],
)
def test_prepare_refuses_wrong_or_disabled_yaml_rules(rules, message):
    with pytest.raises(RuleBaselineRepairError, match=message):
        prepare_rule_baseline_repair(
            _Agent(rules), _Store(), config=_signing_config(), expected_rule_count=40
        )


@pytest.mark.parametrize("store_type", [_Store, _ViewOnlyStore])
def test_repair_atomically_activates_signed_baseline_and_keeps_history(store_type):
    store = store_type()
    config = _signing_config()
    plan = prepare_rule_baseline_repair(
        _Agent(_rules()), store, config=config, expected_rule_count=40
    )

    result = repair_rule_baseline(plan, store, config=config)

    assert result.applied is True
    assert result.revision == 8
    assert result.active_version_id == plan.candidate_version["version_id"]
    assert len(store.state["rules"]) == 40
    assert store.versions["rules-legacy-unsigned"]["artifact_attestation"]["status"] == "unsigned"
    assert store.versions[result.active_version_id]["artifact_attestation"]["status"] == "signed"


def test_prepare_refuses_adapter_without_governed_capabilities():
    from app.storage import InMemoryStore

    with pytest.raises(RuleBaselineRepairError, match="store lacks governed PostgreSQL capabilities"):
        prepare_rule_baseline_repair(_Agent(_rules()), InMemoryStore(), config=_signing_config())


def test_postgres_baseline_repair_signs_activates_and_verifies_without_top_level_methods(monkeypatch):
    database_url = os.getenv("TEST_DATABASE_URL")
    if not database_url:
        pytest.skip("Set TEST_DATABASE_URL to run production baseline repair integration")

    import psycopg

    from app.agent import ContractReviewAgent
    from app.config import settings
    from app.postgres_store import PostgresStore

    tenant_id = f"tenant-baseline-repair-{uuid.uuid4().hex[:12]}"
    with psycopg.connect(database_url) as conn:
        conn.execute(
            "INSERT INTO tenants (tenant_id, display_name) VALUES (%s, %s)",
            (tenant_id, tenant_id),
        )
    owner = PostgresStore(database_url, pool_min_size=1, pool_max_size=2)
    store = owner.for_tenant(tenant_id)
    try:
        assert not hasattr(store, "get_rule_runtime_state")
        config = _signing_config()
        # The adapter independently verifies against its runtime trust config.
        monkeypatch.setattr(settings, "rule_artifact_signing_key_id", config.rule_artifact_signing_key_id)
        monkeypatch.setattr(
            settings, "rule_artifact_signing_public_key_base64",
            config.rule_artifact_signing_public_key_base64,
        )
        agent = ContractReviewAgent()
        plan = prepare_rule_baseline_repair(agent, store, config=config)
        assert plan.repair_required is True
        assert store.views.rules.get_rule_runtime_state() is None
        assert store.views.audit.list_audit_logs() == []

        result = repair_rule_baseline(plan, store, config=config)
        assert result.rule_count == 40
        assert result.artifact_status == "signed"
        assert result.audit_chain_valid is True
        assert result.revision == 1
        assert store.views.audit.list_audit_logs()[0].action == "rule.baseline.repair"
        assert prepare_rule_baseline_repair(agent, store, config=config).repair_required is False
    finally:
        store.close()
        owner.close()


def test_repair_refuses_cas_conflict_without_reporting_success():
    store = _Store()
    config = _signing_config()
    plan = prepare_rule_baseline_repair(
        _Agent(_rules()), store, config=config, expected_rule_count=40
    )
    store.state["revision"] += 1

    with pytest.raises(RuleBaselineRepairError, match="concurrently"):
        repair_rule_baseline(plan, store, config=config)


def test_repair_refuses_invalid_audit_chain_after_apply():
    store = _Store()
    store.audit_valid = False
    config = _signing_config()
    plan = prepare_rule_baseline_repair(
        _Agent(_rules()), store, config=config, expected_rule_count=40
    )

    with pytest.raises(RuleBaselineRepairError, match="audit chain"):
        repair_rule_baseline(plan, store, config=config)
    assert store.writes == 0


def test_repair_is_idempotent_after_a_verified_baseline_is_active():
    store = _Store()
    config = _signing_config()
    first = prepare_rule_baseline_repair(
        _Agent(_rules()), store, config=config, expected_rule_count=40
    )
    repair_rule_baseline(first, store, config=config)

    second = prepare_rule_baseline_repair(
        _Agent(_rules()), store, config=config, expected_rule_count=40
    )

    assert second.repair_required is False
    with pytest.raises(RuleBaselineRepairError, match="does not require repair"):
        repair_rule_baseline(second, store, config=config)
    assert store.writes == 1


@pytest.mark.parametrize("audit_valid", [True, False])
def test_cli_if_needed_preserves_verified_baseline_and_checks_audit(monkeypatch, capsys, audit_valid):
    from scripts import repair_production_rule_baseline as cli

    store = _Store()
    config = _signing_config()
    first = prepare_rule_baseline_repair(_Agent(_rules()), store, config=config)
    repair_rule_baseline(first, store, config=config)
    store.audit_valid = audit_valid
    closed = []
    store.close = lambda: closed.append(True)
    config.database_url = "test-connection-unused"
    config.database_pool_min_size = config.database_pool_max_size = 1
    config.database_pool_timeout = 10
    config.validate_security = lambda: None
    monkeypatch.setattr(cli, "settings", config)
    monkeypatch.setattr(cli, "PostgresStore", lambda *args, **kwargs: store)
    monkeypatch.setattr(cli, "ContractReviewAgent", lambda: _Agent(_rules()))
    monkeypatch.setattr(sys, "argv", ["repair", "--apply", "--if-needed"])

    if audit_valid:
        assert cli.main() == 0
        assert json.loads(capsys.readouterr().out)["mode"] == "already-initialized"
    else:
        with pytest.raises(SystemExit) as error:
            cli.main()
        assert error.value.code == 2
    assert store.writes == 1
    assert store.state["revision"] == 8
    assert closed == [True]
