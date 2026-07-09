"""Persistence for runtime rule snapshots."""
from __future__ import annotations

import json
import shutil
from datetime import datetime, timezone
from pathlib import Path

import yaml


class RuleVersionStore:
    """File-backed rule version snapshots."""

    def __init__(self, rules_path: str | Path) -> None:
        self.rules_path = Path(rules_path)

    def save(
        self,
        *,
        message: str,
        contract_type: str,
        aliases: dict[str, str],
        rules: list[dict],
    ) -> dict:
        version_dir = self.versions_dir()
        version_dir.mkdir(parents=True, exist_ok=True)
        base_version_id = datetime.now(timezone.utc).strftime("rules-%Y%m%d-%H%M%S")
        version_id = base_version_id
        snapshot_dir = version_dir / version_id
        suffix = 1
        while snapshot_dir.exists():
            suffix += 1
            version_id = f"{base_version_id}-{suffix:02d}"
            snapshot_dir = version_dir / version_id
        snapshot_dir.mkdir()

        manifest = {
            "version_id": version_id,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "message": message or "保存运行时规则配置",
            "rule_count": len(rules),
            "rules_path": str(self.rules_path),
        }

        if self.rules_path.is_dir():
            for source in sorted(self.rules_path.glob("*.yaml")):
                if source.is_file():
                    shutil.copy2(source, snapshot_dir / source.name)
            target = snapshot_dir / "runtime_rules.yaml"
        else:
            shutil.copy2(self.rules_path, snapshot_dir / self.rules_path.name)
            target = snapshot_dir / self.rules_path.name

        target.write_text(
            yaml.safe_dump(
                {
                    "version": version_id,
                    "contract_type": contract_type or "general_commercial",
                    "aliases": aliases,
                    "rules": [serializable_rule(rule) for rule in rules],
                },
                allow_unicode=True,
                sort_keys=False,
            ),
            encoding="utf-8",
        )
        (snapshot_dir / "manifest.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        return manifest

    def list(self) -> list[dict]:
        version_dir = self.versions_dir()
        if not version_dir.exists():
            return []
        versions = []
        for path in sorted(version_dir.iterdir(), reverse=True):
            manifest_path = path / "manifest.json"
            if not manifest_path.exists():
                continue
            versions.append(json.loads(manifest_path.read_text(encoding="utf-8")))
        return versions

    def delete(self, version_id: str) -> dict | None:
        snapshot_dir = self.versions_dir() / version_id
        manifest_path = snapshot_dir / "manifest.json"
        if not snapshot_dir.exists() or not manifest_path.exists():
            return None
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        shutil.rmtree(snapshot_dir)
        return manifest

    def latest_diff(self) -> dict:
        versions = self.list()
        if len(versions) < 2:
            return {
                "base_version_id": versions[1]["version_id"] if len(versions) > 1 else None,
                "target_version_id": versions[0]["version_id"] if versions else None,
                "added": [],
                "removed": [],
                "modified": [],
                "summary": {"added": 0, "removed": 0, "modified": 0},
            }
        target = versions[0]["version_id"]
        base = versions[1]["version_id"]
        diff = self.diff(base, target)
        return diff if diff is not None else {
            "base_version_id": base,
            "target_version_id": target,
            "added": [],
            "removed": [],
            "modified": [],
            "summary": {"added": 0, "removed": 0, "modified": 0},
        }

    def diff(self, base_version_id: str, target_version_id: str) -> dict | None:
        base = self.load_snapshot(base_version_id)
        target = self.load_snapshot(target_version_id)
        if base is None or target is None:
            return None
        base_rules = {_rule_id(rule): rule for rule in base.get("rules", []) or [] if _rule_id(rule)}
        target_rules = {_rule_id(rule): rule for rule in target.get("rules", []) or [] if _rule_id(rule)}

        added_ids = sorted(set(target_rules) - set(base_rules))
        removed_ids = sorted(set(base_rules) - set(target_rules))
        common_ids = sorted(set(base_rules) & set(target_rules))
        modified = []
        for rule_id in common_ids:
            fields = _changed_fields(base_rules[rule_id], target_rules[rule_id])
            if fields:
                modified.append(
                    {
                        "rule_id": rule_id,
                        "name": str(target_rules[rule_id].get("name") or base_rules[rule_id].get("name") or rule_id),
                        "fields": fields,
                    }
                )
        return {
            "base_version_id": base_version_id,
            "target_version_id": target_version_id,
            "added": [_rule_summary(target_rules[rule_id]) for rule_id in added_ids],
            "removed": [_rule_summary(base_rules[rule_id]) for rule_id in removed_ids],
            "modified": modified,
            "summary": {
                "added": len(added_ids),
                "removed": len(removed_ids),
                "modified": len(modified),
            },
        }

    def load_snapshot(self, version_id: str) -> dict | None:
        snapshot = self.versions_dir() / version_id / "runtime_rules.yaml"
        if not snapshot.exists():
            return None
        return yaml.safe_load(snapshot.read_text(encoding="utf-8")) or {}

    def versions_dir(self) -> Path:
        return self.rules_path.resolve().parent.parent / "data" / "rule_versions"


def serializable_rule(rule: dict) -> dict:
    return {key: value for key, value in rule.items() if not key.startswith("_")}


def _rule_id(rule: dict) -> str:
    return str(rule.get("id") or "")


def _rule_summary(rule: dict) -> dict:
    return {
        "rule_id": _rule_id(rule),
        "name": str(rule.get("name") or rule.get("id") or ""),
        "type": str(rule.get("type") or ""),
        "risk_level": str(rule.get("risk_level") or ""),
    }


def _changed_fields(base: dict, target: dict) -> list[str]:
    keys = sorted(set(base) | set(target))
    fields = []
    for key in keys:
        if key.startswith("_"):
            continue
        if _stable_value(base.get(key)) != _stable_value(target.get(key)):
            fields.append(key)
    return fields


def _stable_value(value) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True)
