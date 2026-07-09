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

import re
from pathlib import Path
from typing import Optional

import yaml

from app.logger import get_logger
from app.models import (
    Clause,
    Evidence,
    Finding,
    FindingType,
    ReviewPerspective,
    RiskLevel,
    SourceType,
)
from app.text_normalize import (
    normalize_for_match,
    parse_daily_rate,
    parse_duration_days,
    parse_number,
    parse_rate_percent,
)
from app.rule_version_store import RuleVersionStore
from app.rule_metadata import (
    applicable_contract_types,
    rule_display_id,
    rule_display_language,
)
from app.review_roles import ReviewRoleProfile, get_review_role

logger = get_logger(__name__)


class RuleEngine:
    """加载并执行合同审查规则库。"""

    def __init__(self, rules_path: str | Path):
        self.rules_path = Path(rules_path)
        self.version: str = ""
        self.contract_type: str = ""
        self.aliases: dict[str, str] = {}
        self.rules: list[dict] = []
        self.version_store = RuleVersionStore(self.rules_path)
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
        # 别名宏:各 YAML 文档顶部 aliases 合并,供 ${NAME} 在 any_of/none_of 里展开。
        self.aliases = {}
        for data in docs:
            for key, value in (data.get("aliases") or {}).items():
                self.aliases[str(key)] = str(value)

        self.rules = []
        for data in docs:
            # 文档级 apply_contract_types:把作用域下发到本文档所有未单独声明的规则。
            # 用于让整份 CUAD 英文规则库只在 contract_type="cuad" 时挂载,
            # 不在中文合同上空转(40+ 条英文正则每次全落空且偶发误报)。
            scope = data.get("apply_contract_types")
            for rule in (data.get("rules", []) or []):
                if scope and not rule.get("contract_types"):
                    rule["contract_types"] = list(scope)
                self.rules.append(rule)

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
        review_perspective: ReviewPerspective | str = ReviewPerspective.NEUTRAL,
    ) -> list[Finding]:
        """对全文 + 条款执行全部规则,返回 Finding 列表。"""
        findings: list[Finding] = []
        seq = _Counter()
        role = get_review_role(review_perspective)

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
                findings.extend(self._check_pattern(rule, clauses, seq, role))
            else:
                logger.warning("未知规则类型: %s (rule=%s)", rtype, rule.get("id"))

        logger.info("规则引擎命中 %d 条", len(findings))
        return findings

    def list_rules(self) -> list[dict]:
        """返回可供管理界面展示的规则元数据。"""
        out = []
        for rule in self.rules:
            language = rule_display_language(rule)
            out.append(
                {
                    "id": rule.get("id", ""),
                    "display_id": rule_display_id(rule, language),
                    "language": language,
                    "name": rule.get("name", ""),
                    "type": rule.get("type", ""),
                    "finding_type": rule.get("finding_type", ""),
                    "risk_level": rule.get("risk_level", ""),
                    "enabled": rule.get("enabled", True) is not False,
                    "reference": rule.get("reference", ""),
                    "suggestion": rule.get("suggestion", ""),
                    "keywords": list(rule.get("keywords", []) or []),
                    "any_of": list(rule.get("any_of", []) or []),
                    "none_of": list(rule.get("none_of", []) or []),
                    "capture_hint": rule.get("capture_hint", ""),
                    "value_kind": rule.get("value_kind", ""),
                    "unit_label": rule.get("unit_label", ""),
                    "threshold": rule.get("threshold"),
                    "compare": rule.get("compare", ""),
                    "contract_types": list(rule.get("contract_types", []) or []),
                    "exclude_contract_types": list(
                        rule.get("exclude_contract_types", []) or []
                    ),
                    "applicable_contract_types": applicable_contract_types(rule),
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
            "none_of",
            "capture_hint",
            "value_kind",
            "unit_label",
            "threshold",
            "compare",
            "contract_types",
            "exclude_contract_types",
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

    def delete_rule(self, rule_id: str) -> dict | None:
        """删除一条运行时规则。调用 save_version 后可持久化为规则版本。"""
        for index, rule in enumerate(self.rules):
            if rule.get("id") != rule_id:
                continue
            deleted = self.list_rules()[index]
            self.rules.pop(index)
            return deleted
        return None

    def save_version(self, message: str = "") -> dict:
        """将当前运行时规则保存为一个可回滚版本。"""
        return self.version_store.save(
            message=message,
            contract_type=self.contract_type,
            aliases=self.aliases,
            rules=self.rules,
        )

    def list_versions(self) -> list[dict]:
        """列出已保存的规则版本。"""
        return self.version_store.list()

    def delete_version(self, version_id: str) -> dict | None:
        """删除某个已保存的规则版本快照。"""
        return self.version_store.delete(version_id)

    def latest_version_diff(self) -> dict:
        """对比最新规则版本和上一规则版本。"""
        return self.version_store.latest_diff()

    def rollback_version(self, version_id: str) -> dict | None:
        """把运行时规则回滚到某个已保存版本。"""
        data = self.version_store.load_snapshot(version_id)
        if data is None:
            return None
        self.version = str(data.get("version", version_id))
        self.contract_type = str(data.get("contract_type", self.contract_type))
        if data.get("aliases"):
            self.aliases = {str(k): str(v) for k, v in data["aliases"].items()}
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
        review_perspective: ReviewPerspective | str = ReviewPerspective.NEUTRAL,
    ) -> list[Finding]:
        """用当前规则配置测试一段文本。"""
        from app.parser import split_clauses

        return self.run(
            text,
            split_clauses(text),
            contract_type=contract_type,
            review_perspective=review_perspective,
        )

    def _compile_rule(self, rule: dict) -> None:
        rule.pop("_compiled", None)
        rule.pop("_capture", None)
        rule.pop("_none_of", None)
        if rule.get("type") == "pattern":
            rule["_compiled"] = [
                re.compile(self._expand_aliases(p), re.DOTALL)
                for p in rule.get("any_of", [])
            ]
            rule["_none_of"] = [
                re.compile(self._expand_aliases(p), re.DOTALL)
                for p in (rule.get("none_of") or [])
            ]
        if rule.get("capture_hint"):
            rule["_capture"] = re.compile(rule["capture_hint"])

    def _expand_aliases(self, pattern: str) -> str:
        """把 ${NAME} 展开为 (?:别名内容)。未知别名原样保留,便于排错。"""
        def repl(m: "re.Match[str]") -> str:
            key = m.group(1)
            if key in self.aliases:
                return f"(?:{self.aliases[key]})"
            logger.warning("规则引用了未定义的别名 ${%s}", key)
            return m.group(0)

        return re.sub(r"\$\{([A-Za-z0-9_]+)\}", repl, pattern)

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
        self,
        rule: dict,
        clauses: list[Clause],
        seq: "_Counter",
        role: ReviewRoleProfile,
    ) -> list[Finding]:
        out: list[Finding] = []
        threshold = rule.get("threshold")
        compare = rule.get("compare")
        capture: Optional[re.Pattern] = rule.get("_capture")
        value_kind = rule.get("value_kind")

        for clause in clauses:
            matched = self._match_clause(rule, clause.text)
            if matched is None:
                continue
            # matched = (原文命中片段, 规范化命中片段)。数值判断用规范化片段,
            # 展示/引用用原文片段,保证报告忠实于合同原文。
            orig_text, norm_text = matched
            impacted_side = _party_impact_side(f"{orig_text}。{clause.text}", role)
            if not _role_allows_pattern_hit(rule, role, impacted_side):
                continue

            # 若配置了数值阈值,做进一步判断(如付款周期 > 60 天才算风险)
            if threshold is not None:
                value = self._extract_value(rule, capture, value_kind, norm_text)
                if value is None:
                    # 命中模式但取不到数值 -> 保守起见仍报,但降一级并说明
                    detail = (
                        f"命中风险表述,但未能自动提取数值做阈值判断,建议人工确认。"
                        f"命中内容:{_snippet(orig_text)}"
                    )
                elif not _threshold_hit(value, threshold, compare):
                    continue  # 未超阈值,不算风险
                else:
                    unit = rule.get("unit_label", "")
                    detail = (
                        f"检测到数值 {_fmt_num(value)}{unit},{_compare_desc(compare)}"
                        f"阈值 {_fmt_num(threshold)}{unit},存在风险。"
                        f"命中内容:{_snippet(orig_text)}"
                    )
            else:
                detail = f"命中风险表述:{_snippet(orig_text)}"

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
                        quote=_snippet(orig_text, limit=120),
                    ),
                    metadata={
                        "review_role": role.role_code,
                        "role_label": role.label,
                        "impacted_side": impacted_side,
                        "role_adjusted": role.perspective != ReviewPerspective.NEUTRAL,
                    },
                )
            )
        return out

    # ------------------------------------------------------------------ #
    # 匹配辅助
    # ------------------------------------------------------------------ #
    @staticmethod
    def _match_clause(rule: dict, text: str) -> Optional[tuple[str, str]]:
        """在**规范化文本**上匹配,返回 (原文命中片段, 规范化命中片段) 或 None。

        规范化(全角→半角)是长度守恒的,故规范化文本上的匹配区间 [s, e)
        可原样切回原文 text[s:e],既让全角数字/％ 可被命中,又保证引用忠实原文。

        none_of:若任一排除正则在该条款命中,则整条规则对该条款不适用
        (用于压制上下文盲区误报,如担保合同里的"连带责任"、行纪合同里的"独家")。
        """
        norm = normalize_for_match(text)

        for anti in rule.get("_none_of", []):
            if anti.search(norm):
                return None

        for pat in rule.get("_compiled", []):
            m = pat.search(norm)
            if m:
                s, e = m.start(), m.end()
                return text[s:e], m.group(0)
        return None

    @staticmethod
    def _extract_value(
        rule: dict,
        capture: Optional[re.Pattern],
        value_kind: Optional[str],
        norm_text: str,
    ) -> Optional[float]:
        """按 value_kind 从规范化命中片段提取用于阈值判断的数值。

        rate_percent : 费率百分比(万分之五=0.05,百分之八=8,20%=20)
        rate_percent_daily : 日费率,锚定"每/按 日/天"标记之后的费率
        number       : 首个数值(阿拉伯或中文,如 九十日=90)
        duration_days: 直接挂在天/日单位上的数值,忽略年份/月份
        其它/未指定   : 回退到 capture_hint 正则(向后兼容既有规则)
        """
        if value_kind == "rate_percent_daily":
            return parse_daily_rate(norm_text)
        if value_kind == "rate_percent":
            return parse_rate_percent(norm_text)
        if value_kind == "duration_days":
            return parse_duration_days(norm_text)
        if value_kind == "number":
            return parse_number(norm_text)
        if capture is not None:
            m = capture.search(norm_text)
            if m:
                try:
                    return float(m.group(1))
                except (ValueError, IndexError):
                    return None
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
    excludes = [str(item) for item in (rule.get("exclude_contract_types") or [])]
    if contract_type in excludes:
        return False
    scopes = [str(item) for item in (rule.get("contract_types") or [])]
    if not scopes:
        return True
    return contract_type in scopes or "all" in scopes


def _role_allows_pattern_hit(
    rule: dict,
    role: ReviewRoleProfile,
    impacted_side: str | None,
) -> bool:
    if role.perspective == ReviewPerspective.NEUTRAL:
        return True
    finding_type = str(rule.get("finding_type", ""))
    if finding_type != FindingType.UNFAVORABLE.value:
        return True
    if impacted_side is None:
        return True
    return impacted_side == "self"


def _party_impact_side(text: str, role: ReviewRoleProfile) -> str | None:
    """Return whether a party-specific clause likely hurts self or counterparty.

    The heuristic is intentionally narrow: it only classifies explicit clauses
    that grant one party unilateral rights or impose clear obligations/liability
    on one party. Ambiguous or balanced wording remains visible for review.
    """
    if role.perspective == ReviewPerspective.NEUTRAL:
        return None
    norm = normalize_for_match(text)
    self_party = _alias_regex(role.self_aliases)
    counterparty = _alias_regex(role.counterparty_aliases)
    right_terms = r"(?:有权|可|可以|有权单方|单方|自行|无需.*同意|不经.*同意)"
    burden_terms = r"(?:不得|应当|应|必须|承担|赔偿|负责|保证|承诺|无权|不得单方)"

    self_has_right = re.search(f"{self_party}.{{0,24}}{right_terms}", norm) is not None
    counterparty_has_right = re.search(f"{counterparty}.{{0,24}}{right_terms}", norm) is not None
    self_burdened = re.search(f"{self_party}.{{0,24}}{burden_terms}", norm) is not None
    counterparty_burdened = re.search(f"{counterparty}.{{0,24}}{burden_terms}", norm) is not None

    if counterparty_has_right and not self_has_right and not counterparty_burdened:
        return "self"
    if self_has_right and not counterparty_has_right and not self_burdened:
        return "counterparty"
    if self_burdened and not counterparty_burdened and not self_has_right:
        return "self"
    if counterparty_burdened and not self_burdened and not counterparty_has_right:
        return "counterparty"
    return None


def _alias_regex(aliases: tuple[str, ...]) -> str:
    return "(?:" + "|".join(re.escape(alias) for alias in aliases) + ")"


def _fmt_num(value: float) -> str:
    """整数不带小数点(60 而非 60.0),小数最多保留 4 位。"""
    if value == int(value):
        return str(int(value))
    return f"{value:.4f}".rstrip("0").rstrip(".")


def _snippet(text: str, limit: int = 80) -> str:
    text = re.sub(r"\s+", " ", text).strip()
    return text if len(text) <= limit else text[:limit] + "…"
