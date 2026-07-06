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
        version_id = datetime.now(timezone.utc).strftime("rules-%Y%m%d-%H%M%S")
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

    def load_snapshot(self, version_id: str) -> dict | None:
        snapshot = self.versions_dir() / version_id / "runtime_rules.yaml"
        if not snapshot.exists():
            return None
        return yaml.safe_load(snapshot.read_text(encoding="utf-8")) or {}

    def versions_dir(self) -> Path:
        return self.rules_path.resolve().parent.parent / "data" / "rule_versions"


def serializable_rule(rule: dict) -> dict:
    return {key: value for key, value in rule.items() if not key.startswith("_")}
