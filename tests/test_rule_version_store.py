"""Rule version persistence and path safety regression tests."""
from __future__ import annotations

import json

from app.rule_engine import RuleEngine
from app.rule_version_store import RuleVersionStore


def _write_rules(rules_path):
    rules_path.mkdir(parents=True)
    (rules_path / "patterns.yaml").write_text(
        """
version: base
contract_type: general_commercial
rules:
  - id: R-ACTIVE
    name: 激活版本测试
    type: pattern
    finding_type: risky_clause
    risk_level: low
    any_of: ["测试"]
    reference: 测试
    suggestion: 原建议
""",
        encoding="utf-8",
    )


def test_active_snapshot_is_restored_after_engine_restart(tmp_path):
    rules_path = tmp_path / "project" / "rules"
    _write_rules(rules_path)
    engine = RuleEngine(rules_path)
    engine.update_rule("R-ACTIVE", {"suggestion": "新建议"})

    manifest = engine.save_version("激活版本")
    restarted = RuleEngine(rules_path)

    rule = next(item for item in restarted.list_rules() if item["id"] == "R-ACTIVE")
    assert restarted.version == manifest["version_id"]
    assert rule["suggestion"] == "新建议"


def test_invalid_or_stale_active_version_is_ignored(tmp_path):
    rules_path = tmp_path / "project" / "rules"
    _write_rules(rules_path)
    store = RuleVersionStore(rules_path)
    store.versions_dir().mkdir(parents=True)

    (store.versions_dir() / "active.json").write_text(
        json.dumps({"version_id": "../../outside"}),
        encoding="utf-8",
    )
    assert store.active_version_id() is None

    (store.versions_dir() / "active.json").write_text(
        json.dumps({"version_id": "rules-20260101-000000"}),
        encoding="utf-8",
    )
    assert store.active_version_id() is None


def test_deleting_active_version_clears_pointer(tmp_path):
    rules_path = tmp_path / "project" / "rules"
    _write_rules(rules_path)
    engine = RuleEngine(rules_path)
    manifest = engine.save_version("待删除")

    assert engine.delete_version(manifest["version_id"]) is not None
    assert engine.version_store.active_version_id() is None
    assert not (engine.version_store.versions_dir() / "active.json").exists()
