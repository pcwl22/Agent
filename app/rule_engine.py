"""
规则引擎 —— 确定性护栏层

职责:
    加载 YAML 规则库,对合同条款做确定性匹配(正则/关键词),产出 Finding。

设计要点:
    1. 与 LLM 互补:规则命中的结果 100% 可复现、可审计,不依赖模型发挥。
    2. 每条 Finding 都带 Evidence(source_type=RULE + rule_id + reference),
       保证"凭什么下这个结论"可追溯。
    3. 两类规则:
         presence  必备条款检测 —— 全文关键词都缺失 -> 缺失风险
         pattern   风险模式检测 —— 命中正则(可选数值阈值)-> 风险条款
    4. 规则库与代码分离,业务人员改 YAML 即可扩展,无需改代码。
"""
from __future__ import annotations

import json
import re
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import yaml

from app.logger import get_logger
from app.models import (
    Clause,
    Evidence,
    Finding,
    FindingType,
    RiskLevel,
    SourceType,
)

logger = get_logger(__name__)


class RuleEngine:
    """加载并执行合同审查规则库。"""

    def __init__(self, rules_path: str | Path):
        self.rules_path = Path(rules_path)
        self.version: str = ""
        self.contract_type: str = ""
        self.rules: list[dict] = []
        self._load()

    # ------------------------------------------------------------------ #
    # 加载
    # ------------------------------------------------------------------ #
    def _load(self) -> None:
        if not self.rules_path.exists():
            raise FileNotFoundError(f"规则库不存在: {self.rules_path}")

        docs = self._load_yaml_documents()
        versions = [str(d.get("version", "")) for d in docs if d.get("version")]
        self.version = ",".join(dict.fromkeys(versions))
        self.contract_type = next(
            (d.get("contract_type", "") for d in docs if d.get("contract_type")),
            "",
        )
        self.rules = []
        for data in docs:
            self.rules.extend(data.get("rules", []) or [])

        for rule in self.rules:
            self._compile_rule(rule)

        logger.info(
            "规则库加载完成: %s v%s, 共 %d 条规则",
            self.contract_type,
            self.version,
            len(self.rules),
        )

    def _load_yaml_documents(self) -> list[dict]:
        if self.rules_path.is_dir():
            paths = sorted(
                p for p in self.rules_path.glob("*.yaml") if p.is_file()
            )
            if not paths:
                raise FileNotFoundError(f"规则目录为空: {self.rules_path}")
        else:
            paths = [self.rules_path]

        docs: list[dict] = []
        for path in paths:
            with path.open("r", encoding="utf-8") as f:
                docs.append(yaml.safe_load(f) or {})
        return docs

    # ------------------------------------------------------------------ #
    # 执行入口
    # ------------------------------------------------------------------ #
    def run(
        self,
        full_text: str,
        clauses: list[Clause],
        *,
        contract_type: str = "general_commercial",
    ) -> list[Finding]:
        """对全文 + 条款执行全部规则,返回 Finding 列表。"""
        findings: list[Finding] = []
        seq = _Counter()

        for rule in self.rules:
            if rule.get("enabled") is False:
                continue
            if not _rule_applies_to_contract(rule, contract_type):
                continue
            rtype = rule.get("type")
            if rtype == "presence":
                f = self._check_presence(rule, full_text, seq)
                if f:
                    findings.append(f)
            elif rtype == "pattern":
                findings.extend(self._check_pattern(rule, clauses, seq))
            else:
                logger.warning("未知规则类型: %s (rule=%s)", rtype, rule.get("id"))

        logger.info("规则引擎命中 %d 条", len(findings))
        return findings

    def list_rules(self) -> list[dict]:
        """返回可供管理界面展示的规则元数据。"""
        out = []
        for rule in self.rules:
            out.append(
                {
                    "id": rule.get("id", ""),
                    "name": rule.get("name", ""),
                    "type": rule.get("type", ""),
                    "finding_type": rule.get("finding_type", ""),
                    "risk_level": rule.get("risk_level", ""),
                    "enabled": rule.get("enabled", True) is not False,
                    "reference": rule.get("reference", ""),
                    "suggestion": rule.get("suggestion", ""),
                    "keywords": list(rule.get("keywords", []) or []),
                    "any_of": list(rule.get("any_of", []) or []),
                    "capture_hint": rule.get("capture_hint", ""),
                    "threshold": rule.get("threshold"),
                    "compare": rule.get("compare", ""),
                    "contract_types": list(rule.get("contract_types", []) or []),
                }
            )
        return out

    def update_rule(self, rule_id: str, updates: dict) -> dict | None:
        """更新运行时规则配置。调用 save_version 后可持久化为规则版本。"""
        editable_keys = {
            "enabled",
            "name",
            "risk_level",
            "reference",
            "suggestion",
            "keywords",
            "any_of",
            "capture_hint",
            "threshold",
            "compare",
            "contract_types",
        }
        for rule in self.rules:
            if rule.get("id") != rule_id:
                continue
            for key, value in updates.items():
                if key in editable_keys and value is not None:
                    rule[key] = value
            self._compile_rule(rule)
            return next(item for item in self.list_rules() if item["id"] == rule_id)
        return None

    def save_version(self, message: str = "") -> dict:
        """将当前运行时规则保存为一个可回滚版本。"""
        version_dir = self._versions_dir()
        version_dir.mkdir(parents=True, exist_ok=True)
        version_id = datetime.now(timezone.utc).strftime("rules-%Y%m%d-%H%M%S")
        snapshot_dir = version_dir / version_id
        snapshot_dir.mkdir()

        manifest = {
            "version_id": version_id,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "message": message or "保存运行时规则配置",
            "rule_count": len(self.rules),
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
                    "contract_type": self.contract_type or "general_commercial",
                    "rules": [self._serializable_rule(rule) for rule in self.rules],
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

    def list_versions(self) -> list[dict]:
        """列出已保存的规则版本。"""
        version_dir = self._versions_dir()
        if not version_dir.exists():
            return []
        versions = []
        for path in sorted(version_dir.iterdir(), reverse=True):
            manifest_path = path / "manifest.json"
            if not manifest_path.exists():
                continue
            versions.append(json.loads(manifest_path.read_text(encoding="utf-8")))
        return versions

    def rollback_version(self, version_id: str) -> dict | None:
        """把运行时规则回滚到某个已保存版本。"""
        snapshot = self._versions_dir() / version_id / "runtime_rules.yaml"
        if not snapshot.exists():
            return None
        data = yaml.safe_load(snapshot.read_text(encoding="utf-8")) or {}
        self.version = str(data.get("version", version_id))
        self.contract_type = str(data.get("contract_type", self.contract_type))
        self.rules = data.get("rules", []) or []
        for rule in self.rules:
            self._compile_rule(rule)
        return {
            "version_id": version_id,
            "rule_count": len(self.rules),
            "message": "已回滚到指定规则版本",
        }

    def test_text(
        self,
        text: str,
        *,
        contract_type: str = "general_commercial",
    ) -> list[Finding]:
        """用当前规则配置测试一段文本。"""
        from app.parser import split_clauses

        return self.run(text, split_clauses(text), contract_type=contract_type)

    @staticmethod
    def _compile_rule(rule: dict) -> None:
        rule.pop("_compiled", None)
        rule.pop("_capture", None)
        if rule.get("type") == "pattern":
            rule["_compiled"] = [re.compile(p) for p in rule.get("any_of", [])]
        if rule.get("capture_hint"):
            rule["_capture"] = re.compile(rule["capture_hint"])

    def _versions_dir(self) -> Path:
        return self.rules_path.resolve().parent.parent / "data" / "rule_versions"

    @staticmethod
    def _serializable_rule(rule: dict) -> dict:
        return {
            key: value
            for key, value in rule.items()
            if not key.startswith("_")
        }

    # ------------------------------------------------------------------ #
    # presence:必备条款检测
    # ------------------------------------------------------------------ #
    def _check_presence(
        self, rule: dict, full_text: str, seq: "_Counter"
    ) -> Optional[Finding]:
        keywords = rule.get("keywords", [])
        # 任一关键词出现即视为该条款存在
        if any(kw in full_text for kw in keywords):
            return None

        # 全部缺失 -> 命中(缺失风险)
        return Finding(
            id=seq.next(),
            finding_type=FindingType(rule.get("finding_type", "missing_clause")),
            risk_level=RiskLevel(rule.get("risk_level", "medium")),
            title=rule.get("name", "缺失必备条款"),
            detail=f"未检测到「{rule.get('name', '')}」相关内容,该合同可能缺失此必备条款。",
            suggestion=rule.get("suggestion", ""),
            clause_id=None,  # 缺失类无关联条款
            evidence=Evidence(
                source_type=SourceType.RULE,
                rule_id=rule.get("id"),
                reference=rule.get("reference"),
                quote=None,
            ),
        )

    # ------------------------------------------------------------------ #
    # pattern:风险模式检测
    # ------------------------------------------------------------------ #
    def _check_pattern(
        self, rule: dict, clauses: list[Clause], seq: "_Counter"
    ) -> list[Finding]:
        out: list[Finding] = []
        threshold = rule.get("threshold")
        compare = rule.get("compare")
        capture: Optional[re.Pattern] = rule.get("_capture")

        for clause in clauses:
            matched_text = self._match_clause(rule, clause.text)
            if matched_text is None:
                continue

            # 若配置了数值阈值,做进一步判断(如付款周期 > 60 天才算风险)
            if threshold is not None and capture is not None:
                value = self._extract_number(capture, matched_text)
                if value is None:
                    # 命中模式但取不到数值 -> 保守起见仍报,但降一级并说明
                    detail = (
                        f"命中风险表述,但未能自动提取数值做阈值判断,建议人工确认。"
                        f"命中内容:{_snippet(matched_text)}"
                    )
                elif not _threshold_hit(value, threshold, compare):
                    continue  # 未超阈值,不算风险
                else:
                    detail = (
                        f"检测到数值 {value},{_compare_desc(compare)}阈值 {threshold},"
                        f"存在风险。命中内容:{_snippet(matched_text)}"
                    )
            else:
                detail = f"命中风险表述:{_snippet(matched_text)}"

            out.append(
                Finding(
                    id=seq.next(),
                    finding_type=FindingType(rule.get("finding_type", "risky_clause")),
                    risk_level=RiskLevel(rule.get("risk_level", "medium")),
                    title=rule.get("name", "风险条款"),
                    detail=detail,
                    suggestion=rule.get("suggestion", ""),
                    clause_id=clause.id,
                    evidence=Evidence(
                        source_type=SourceType.RULE,
                        rule_id=rule.get("id"),
                        reference=rule.get("reference"),
                        quote=_snippet(matched_text, limit=120),
                    ),
                )
            )
        return out

    # ------------------------------------------------------------------ #
    # 匹配辅助
    # ------------------------------------------------------------------ #
    @staticmethod
    def _match_clause(rule: dict, text: str) -> Optional[str]:
        """任一正则命中即返回**精确命中片段** m.group(0),否则 None。

        注意:这里刻意返回精确命中,而非前后 padding 的上下文。
        padding 会把命中处之前的无关数字(如条款里先出现的金额)带进来,
        污染后续 _extract_number 的阈值判断(付款周期误取到价款数字)。
        """
        for pat in rule.get("_compiled", []):
            m = pat.search(text)
            if m:
                return m.group(0)
        return None

    @staticmethod
    def _extract_number(capture: re.Pattern, text: str) -> Optional[float]:
        m = capture.search(text)
        if not m:
            return None
        try:
            return float(m.group(1))
        except (ValueError, IndexError):
            return None


# --------------------------------------------------------------------------- #
# 模块级小工具
# --------------------------------------------------------------------------- #
class _Counter:
    """生成 f-001 形式的自增 finding id。"""

    def __init__(self) -> None:
        self._n = 0

    def next(self) -> str:
        self._n += 1
        return f"f-{self._n:03d}"


def _threshold_hit(value: float, threshold: float, compare: Optional[str]) -> bool:
    if compare == "gt":
        return value > threshold
    if compare == "lt":
        return value < threshold
    return False


def _compare_desc(compare: Optional[str]) -> str:
    return {"gt": "超过", "lt": "低于"}.get(compare or "", "达到")


def _rule_applies_to_contract(rule: dict, contract_type: str) -> bool:
    scopes = [str(item) for item in (rule.get("contract_types") or [])]
    if not scopes:
        return True
    return contract_type in scopes or "all" in scopes


def _snippet(text: str, limit: int = 80) -> str:
    text = re.sub(r"\s+", " ", text).strip()
    return text if len(text) <= limit else text[:limit] + "…"
