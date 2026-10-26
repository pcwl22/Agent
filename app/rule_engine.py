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

import copy
import itertools
import re
import threading
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterator, Optional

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
from app.rule_version_store import RuleVersionStore, serializable_rule
from app.rule_metadata import (
    applicable_contract_types,
    rule_display_id,
    rule_display_language,
)
from app.review_roles import ReviewRoleProfile, get_review_role

logger = get_logger(__name__)

# 句子边界字符。匹配发生在规范化文本上:全角 ；！？ 已转半角,故半角形态必须在列;
# 。、\n 不在全角转换范围内,原样保留。
_SENTENCE_BREAK_CHARS = "。;；!！?？\n"
_IN_SENTENCE_DOT = "[^。;；!！?？\n]"
# 量词化的 `.`:`.{m,n}` / `.{n}` / `.*` / `.+`(跳过 `\.` 字面量转义)。
_DOT_WINDOW_RE = re.compile(r"(?<!\\)\.(?=\{\d+(?:,\d+)?\}|\*|\+)")


def _sentence_bound(pattern: str) -> str:
    """把邻近窗口里的 `.` 改写为句内字符类,防止跨句缝合误报。"""
    return _DOT_WINDOW_RE.sub(lambda _: _IN_SENTENCE_DOT, pattern)


_NEAR_MAX_TERMS = 4


def _near_patterns(near: dict, rule_id: str = "") -> list[str]:
    """把 `near: {terms, window, unordered}` 展开为句内邻近正则。

    unordered=true 时生成全排列,消灭「A…B / B…A」手写对称变体;
    词项数上限 4(24 个排列),超出直接拒绝以防组合爆炸。
    """
    terms = [str(term) for term in (near.get("terms") or []) if str(term).strip()]
    if len(terms) < 2:
        raise ValueError(f"规则 {rule_id} 的 near.terms 至少需要两个词项")
    if len(terms) > _NEAR_MAX_TERMS:
        raise ValueError(f"规则 {rule_id} 的 near.terms 最多支持 {_NEAR_MAX_TERMS} 个词项")
    window = max(0, int(near.get("window", 24)))
    # Prefer the nearest terms: greedy gaps can swallow a second obligation,
    # leaving the numeric extractor attached to the first (safe) percentage.
    gap = _IN_SENTENCE_DOT + "{0," + str(window) + "}?"
    orders = (
        itertools.permutations(terms) if near.get("unordered") else [tuple(terms)]
    )
    return [gap.join(f"(?:{term})" for term in order) for order in orders]


def _banded_risk(rule: dict, value: float, default: RiskLevel) -> RiskLevel:
    """severity_by_value:按提取到的数值分档定级,首个命中的档位生效。

    例:[{gt: 100, risk: high}] 表示违约金比例 >100% 升为高危,
    其余保持规则默认等级——同一规则不再"日 0.06% 与日 1% 同级"。
    """
    bands = rule.get("severity_by_value")
    if not isinstance(bands, list):
        return default
    for band in bands:
        if not isinstance(band, dict):
            continue
        try:
            level = RiskLevel(str(band.get("risk")))
        except ValueError:
            logger.warning(
                "规则 %s 的 severity_by_value 档位含未知风险等级: %r",
                rule.get("id"),
                band.get("risk"),
            )
            continue
        if "gt" in band and value > float(band["gt"]):
            return level
        if "gte" in band and value >= float(band["gte"]):
            return level
        if "lt" in band and value < float(band["lt"]):
            return level
        if "lte" in band and value <= float(band["lte"]):
            return level
    return default


def _sentence_span(norm: str, start: int, end: int) -> tuple[int, int]:
    """返回覆盖 [start, end) 的句子区间(以句号/分号/问叹号/换行为界)。"""
    left = max(norm.rfind(ch, 0, start) for ch in _SENTENCE_BREAK_CHARS) + 1
    ends = [pos for ch in _SENTENCE_BREAK_CHARS if (pos := norm.find(ch, end)) != -1]
    right = min(ends) if ends else len(norm)
    return left, right


@dataclass(frozen=True, slots=True)
class RuleExecutionSnapshot:
    """Immutable identity and compiled rules used by one review execution."""

    version: str
    revision: int | None
    artifact_identity: dict[str, Any]
    rules: tuple[dict[str, Any], ...]


class RuleEngine:
    """加载并执行合同审查规则库。"""

    def __init__(self, rules_path: str | Path, *, _defer_load: bool = False):
        self.rules_path = Path(rules_path)
        self.version: str = ""
        self.contract_type: str = ""
        self.aliases: dict[str, str] = {}
        self.rules: list[dict] = []
        self._lock = threading.RLock()
        self._shared_revision: int | None = None
        self._shared_artifact_identity: dict[str, Any] = {}
        self.version_store = RuleVersionStore(self.rules_path)
        if not _defer_load:
            self._load()

    @classmethod
    def from_snapshot(cls, rules_path: str | Path, snapshot: dict) -> "RuleEngine":
        """从快照直接构建引擎,跳过磁盘 YAML 加载与全量正则编译。

        临时引擎(规则编辑 shadow、迭代影子、canary 观测)构造后会立刻被
        snapshot 覆盖;每份报告 × 每个 canary deployment 都白读一遍磁盘。
        """
        engine = cls(rules_path, _defer_load=True)
        engine.apply_snapshot(snapshot)
        return engine

    # ------------------------------------------------------------------ #
    # 加载
    # ------------------------------------------------------------------ #
    def _load(self) -> None:
        if not self.rules_path.exists():
            raise FileNotFoundError(f"规则库不存在: {self.rules_path}")

        active = self.version_store.load_active_snapshot()
        if active is not None:
            version_id, data = active
            self._replace_state(
                version=str(data.get("version") or version_id),
                contract_type=str(data.get("contract_type") or "general_commercial"),
                aliases={str(key): str(value) for key, value in (data.get("aliases") or {}).items()},
                rules=data.get("rules", []) or [],
            )
            logger.info("已加载激活规则版本: %s, 共 %d 条规则", version_id, len(self.rules))
            return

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
            # 规则库当前以中文合同规则为主,该机制保留给未来按合同类型拆分
            # YAML 时复用,避免在每条规则上重复声明相同作用域。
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
        return self.run_snapshot(
            self.capture_execution_snapshot(),
            full_text,
            clauses,
            contract_type=contract_type,
            review_perspective=review_perspective,
        )

    def capture_execution_snapshot(self) -> RuleExecutionSnapshot:
        """Capture rules and governed identity under one lock for a review."""
        with self._lock:
            return RuleExecutionSnapshot(
                version=self.version,
                revision=self._shared_revision,
                artifact_identity=copy.deepcopy(self._shared_artifact_identity),
                rules=tuple(copy.deepcopy(self.rules)),
            )

    def run_snapshot(
        self,
        snapshot: RuleExecutionSnapshot,
        full_text: str,
        clauses: list[Clause],
        *,
        contract_type: str = "general_commercial",
        review_perspective: ReviewPerspective | str = ReviewPerspective.NEUTRAL,
    ) -> list[Finding]:
        """Execute one immutable rule snapshot without consulting live state."""
        findings: list[Finding] = []
        seq = _Counter()
        role = get_review_role(review_perspective)
        # 规范化按条款只算一次(而不是按 规则×条款 重复),presence 额外做
        # casefold 以兼容英文关键词大小写(如 Confidential)。
        norm_clauses = [normalize_for_match(clause.text) for clause in clauses]
        presence_text = normalize_for_match(full_text).casefold()
        for rule in snapshot.rules:
            if rule.get("enabled") is False:
                continue
            if not _rule_applies_to_contract(rule, contract_type):
                continue
            rtype = rule.get("type")
            if rtype == "presence":
                f = self._check_presence(rule, presence_text, seq)
                if f:
                    findings.append(f)
            elif rtype == "pattern":
                findings.extend(
                    self._check_pattern(rule, clauses, norm_clauses, seq, role)
                )
            else:
                logger.warning("未知规则类型: %s (rule=%s)", rtype, rule.get("id"))

        logger.info("规则引擎命中 %d 条", len(findings))
        return findings

    def list_rules(self) -> list[dict]:
        """返回可供管理界面展示的规则元数据。"""
        out = []
        with self._lock:
            rules = tuple(self.rules)
        for rule in rules:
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
                    "none_of_scope": rule.get("none_of_scope", ""),
                    "cross_sentence": bool(rule.get("cross_sentence", False)),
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
            "none_of_scope",
            "cross_sentence",
            "near",
            "severity_by_value",
            "examples",
            "capture_hint",
            "value_kind",
            "unit_label",
            "threshold",
            "compare",
            "contract_types",
            "exclude_contract_types",
        }
        with self._lock:
            rules = copy.deepcopy(self.rules)
            for rule in rules:
                if rule.get("id") != rule_id:
                    continue
                for key, value in updates.items():
                    if key in editable_keys and value is not None:
                        rule[key] = value
                self._compile_rule(rule, aliases=self.aliases)
                self.rules = rules
                self.version = _dirty_version(self.version)
                return next(item for item in self.list_rules() if item["id"] == rule_id)
        return None

    def delete_rule(self, rule_id: str) -> dict | None:
        """删除一条运行时规则。调用 save_version 后可持久化为规则版本。"""
        with self._lock:
            rules = copy.deepcopy(self.rules)
            for index, rule in enumerate(rules):
                if rule.get("id") != rule_id:
                    continue
                deleted = next(item for item in self.list_rules() if item["id"] == rule_id)
                rules.pop(index)
                self.rules = rules
                self.version = _dirty_version(self.version)
                return deleted
        return None

    def save_version(self, message: str = "") -> dict:
        """将当前运行时规则保存为一个可回滚版本。"""
        with self._lock:
            manifest = self.version_store.save(
                message=message,
                contract_type=self.contract_type,
                aliases=copy.deepcopy(self.aliases),
                rules=copy.deepcopy(self.rules),
            )
            self.version = manifest["version_id"]
            return manifest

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
        aliases = {str(key): str(value) for key, value in (data.get("aliases") or {}).items()}
        rules = copy.deepcopy(data.get("rules", []) or [])
        for rule in rules:
            self._compile_rule(rule, aliases=aliases)
        with self._lock:
            self.version = str(data.get("version", version_id))
            self.contract_type = str(data.get("contract_type", self.contract_type))
            self.aliases = aliases
            self.rules = rules
            self.version_store.set_active(version_id)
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

    def _compile_rule(self, rule: dict, aliases: dict[str, str] | None = None) -> None:
        rule.pop("_compiled", None)
        rule.pop("_capture", None)
        rule.pop("_none_of", None)
        if rule.get("type") == "pattern":
            # 量词化的 `.`(如 .{0,24} / .*)在 DOTALL 下会把两个无关句子缝合成
            # 一次命中(实测误报来源),编译期统一改写为不跨句的字符类;
            # 个别确需跨句的规则可声明 cross_sentence: true 退出改写。
            cross_sentence = bool(rule.get("cross_sentence"))

            def prepare(pattern: str) -> "re.Pattern[str]":
                expanded = self._expand_aliases(pattern, aliases=aliases)
                if not cross_sentence:
                    expanded = _sentence_bound(expanded)
                return re.compile(expanded, re.DOTALL)

            rule["_compiled"] = [prepare(p) for p in rule.get("any_of", [])]
            near = rule.get("near")
            if isinstance(near, dict):
                rule["_compiled"].extend(
                    prepare(p) for p in _near_patterns(near, str(rule.get("id") or ""))
                )
            rule["_none_of"] = [prepare(p) for p in (rule.get("none_of") or [])]
            compare = rule.get("compare")
            if compare not in (None, "", "gt", "gte", "lt", "lte"):
                logger.warning(
                    "规则 %s 的 compare=%r 不受支持(仅 gt/gte/lt/lte),阈值判断将永不命中",
                    rule.get("id"),
                    compare,
                )
        if rule.get("capture_hint"):
            rule["_capture"] = re.compile(rule["capture_hint"])

    def _expand_aliases(self, pattern: str, aliases: dict[str, str] | None = None) -> str:
        """把 ${NAME} 展开为 (?:别名内容)。未知别名原样保留,便于排错。"""
        active_aliases = aliases if aliases is not None else self.aliases

        def repl(m: "re.Match[str]") -> str:
            key = m.group(1)
            if key in active_aliases:
                return f"(?:{active_aliases[key]})"
            logger.warning("规则引用了未定义的别名 ${%s}", key)
            return m.group(0)

        return re.sub(r"\$\{([A-Za-z0-9_]+)\}", repl, pattern)

    def _replace_state(
        self,
        *,
        version: str,
        contract_type: str,
        aliases: dict[str, str],
        rules: list[dict],
        revision: int | None = None,
        artifact_identity: dict[str, Any] | None = None,
    ) -> bool:
        prepared = copy.deepcopy(rules)
        for rule in prepared:
            self._compile_rule(rule, aliases=aliases)
        with self._lock:
            if (
                revision is not None
                and self._shared_revision is not None
                and revision < self._shared_revision
            ):
                return False
            self.version = version
            self.contract_type = contract_type
            self.aliases = aliases
            self.rules = prepared
            self._shared_revision = revision
            self._shared_artifact_identity = copy.deepcopy(artifact_identity or {})
            return True

    # ------------------------------------------------------------------ #
    # presence:必备条款检测
    # ------------------------------------------------------------------ #
    def _check_presence(
        self, rule: dict, presence_text: str, seq: "_Counter"
    ) -> Optional[Finding]:
        """presence 在规范化 + casefold 后的全文上判断,与 pattern 路径行为一致。"""
        keywords = rule.get("keywords", [])
        # 任一关键词出现即视为该条款存在(关键词同样规范化 + casefold)
        if any(normalize_for_match(kw).casefold() in presence_text for kw in keywords):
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
        norm_texts: list[str],
        seq: "_Counter",
        role: ReviewRoleProfile,
    ) -> list[Finding]:
        out: list[Finding] = []
        threshold = rule.get("threshold")
        compare = rule.get("compare")
        capture: Optional[re.Pattern] = rule.get("_capture")
        value_kind = rule.get("value_kind")

        for clause, norm in zip(clauses, norm_texts):
            strongest: Finding | None = None
            strongest_priority: tuple[int, bool, float, int] | None = None
            for start, end in self._iter_clause_matches(rule, norm):
                if threshold is None and strongest is not None and start >= strongest.metadata["match_start"]:
                    continue
                finding = self._evaluate_pattern_match(
                    rule, clause, norm, start, end, role,
                    threshold=threshold, compare=compare, capture=capture,
                    value_kind=value_kind,
                )
                if finding is None:
                    continue
                value = finding.metadata.get("threshold_value")
                priority = (
                    finding.risk_level.weight,
                    not finding.metadata.get("threshold_undetermined", False),
                    abs(value - threshold) if value is not None and threshold is not None else 0.0,
                    -start,
                )
                if strongest_priority is None or priority > strongest_priority:
                    strongest, strongest_priority = finding, priority
            # Multiple occurrences or alternate regexes must not inflate the score.
            if strongest is not None:
                strongest.id = seq.next()
                out.append(strongest)
        return out

    def _evaluate_pattern_match(
        self, rule: dict, clause: Clause, norm: str, start: int, end: int,
        role: ReviewRoleProfile, *, threshold: float | None,
        compare: str | None, capture: Optional[re.Pattern], value_kind: str | None,
    ) -> Finding | None:
        # 数值判断使用规范化片段，证据和偏移使用原始条款。
        orig_text, norm_text = clause.text[start:end], norm[start:end]
        impacted_side = None
        if role.perspective != ReviewPerspective.NEUTRAL:
            left, right = _sentence_span(norm, start, end)
            impacted_side = _party_impact_side(norm[left:right], role)
        if not _role_allows_pattern_hit(rule, role, impacted_side):
            return None

        risk_level = RiskLevel(rule.get("risk_level", "medium"))
        metadata: dict[str, Any] = {
            "review_role": role.role_code,
            "role_label": role.label,
            "impacted_side": impacted_side,
            "role_adjusted": role.perspective != ReviewPerspective.NEUTRAL,
            "match_start": start,
            "match_end": end,
        }

        # 若配置了数值阈值,做进一步判断(如付款周期 > 60 天才算风险)
        if threshold is not None:
            value = self._extract_value(rule, capture, value_kind, norm_text)
            if value is None:
                # 命中模式但取不到数值 -> 保守起见仍报,但降一级并标记待人工确认
                risk_level = _downgrade_risk(risk_level)
                metadata["threshold_undetermined"] = True
                detail = (
                    f"命中风险表述,但未能自动提取数值做阈值判断,建议人工确认。"
                    f"命中内容:{_snippet(orig_text)}"
                )
            elif not _threshold_hit(value, threshold, compare):
                return None  # 未超阈值,继续检查本条款内的其他命中
            else:
                risk_level = _banded_risk(rule, value, risk_level)
                metadata["threshold_value"] = value
                unit = rule.get("unit_label", "")
                detail = (
                    f"检测到数值 {_fmt_num(value)}{unit},{_compare_desc(compare)}"
                    f"阈值 {_fmt_num(threshold)}{unit},存在风险。"
                    f"命中内容:{_snippet(orig_text)}"
                )
        else:
            detail = f"命中风险表述:{_snippet(orig_text)}"

        return Finding(
            id="",  # Assign an ID only to the selected clause/rule finding.
            finding_type=FindingType(rule.get("finding_type", "risky_clause")),
            risk_level=risk_level,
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
            metadata=metadata,
        )

    def snapshot(self) -> dict:
        """Return a serializable snapshot suitable for shared persistence."""
        with self._lock:
            return {
                "version": self.version,
                "contract_type": self.contract_type or "general_commercial",
                "aliases": copy.deepcopy(self.aliases),
                "rules": [serializable_rule(copy.deepcopy(rule)) for rule in self.rules],
            }

    def apply_snapshot(
        self,
        snapshot: dict,
        *,
        revision: int | None = None,
        artifact_identity: dict[str, Any] | None = None,
    ) -> bool:
        """Validate and replace runtime state from a shared snapshot."""
        return self._replace_state(
            version=str(snapshot.get("version") or "runtime"),
            contract_type=str(snapshot.get("contract_type") or "general_commercial"),
            aliases={
                str(key): str(value)
                for key, value in (snapshot.get("aliases") or {}).items()
            },
            rules=snapshot.get("rules", []) or [],
            revision=revision,
            artifact_identity=artifact_identity or {},
        )

    def bind_execution_identity(
        self,
        revision: int | None,
        artifact_identity: dict[str, Any],
    ) -> bool:
        """Atomically bind governance identity when rule content is unchanged."""
        with self._lock:
            if (
                revision is not None
                and self._shared_revision is not None
                and revision < self._shared_revision
            ):
                return False
            self._shared_revision = revision
            self._shared_artifact_identity = copy.deepcopy(artifact_identity)
            return True

    # ------------------------------------------------------------------ #
    # 匹配辅助
    # ------------------------------------------------------------------ #
    @staticmethod
    def _match_clause(
        rule: dict, text: str, norm: str | None = None
    ) -> Optional[tuple[str, str]]:
        """在**规范化文本**上匹配,返回 (原文命中片段, 规范化命中片段) 或 None。

        规范化(全角→半角)是长度守恒的,故规范化文本上的匹配区间 [s, e)
        可原样切回原文 text[s:e],既让全角数字/％ 可被命中,又保证引用忠实原文。

        none_of:
            默认作用域为整个条款——任一排除正则命中即整条规则对该条款不适用
            (用于压制上下文盲区误报,如担保合同里的"连带责任")。
            规则声明 none_of_scope: sentence 时,只在 any_of 命中所在句子内判断
            排除——用于同一条款里"交付期限"与"付款账期"并存的场景,排除交付句
            不应连带否决付款句的命中。
            none_of_scope: match 时,只排除命中片段内的反例,用于同句并列义务。
        """
        norm = normalize_for_match(text) if norm is None else norm
        match = next(RuleEngine._iter_clause_matches(rule, norm), None)
        if match is None:
            return None
        start, end = match
        return text[start:end], norm[start:end]

    @staticmethod
    def _iter_clause_matches(rule: dict, norm: str) -> Iterator[tuple[int, int]]:
        """Yield distinct spans after clause/sentence/match exclusions.

        Threshold rules search overlapping starts so that a safe or excluded
        match cannot consume a later risk. Fixed-severity rules keep finditer.
        """
        antis = rule.get("_none_of", [])
        sentence_scope = rule.get("none_of_scope") == "sentence"
        match_scope = rule.get("none_of_scope") == "match"
        if antis and not (sentence_scope or match_scope):
            for anti in antis:
                if anti.search(norm):
                    return

        seen: set[tuple[int, int]] = set()

        def candidates(pat: re.Pattern) -> Iterator[re.Match]:
            if rule.get("threshold") is None:
                yield from pat.finditer(norm)
                return
            pos = 0
            while (m := pat.search(norm, pos)) is not None:
                yield m
                # Advance even on empty patterns and at the end of the clause.
                pos = m.start() + 1
                if pos > len(norm):
                    return

        for pat in rule.get("_compiled", []):
            for m in candidates(pat):
                s, e = m.start(), m.end()
                if s == e or (s, e) in seen:
                    continue
                seen.add((s, e))
                if antis and sentence_scope:
                    left, right = _sentence_span(norm, s, e)
                    segment = norm[left:right]
                    if any(anti.search(segment) for anti in antis):
                        continue
                if antis and match_scope and any(anti.search(norm[s:e]) for anti in antis):
                    continue
                yield s, e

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
    if compare == "gte":
        return value >= threshold
    if compare == "lt":
        return value < threshold
    if compare == "lte":
        return value <= threshold
    return False


def _downgrade_risk(level: RiskLevel) -> RiskLevel:
    """阈值取不到数值时降一级报出(high→medium→low),低危保持低危。"""
    if level == RiskLevel.HIGH:
        return RiskLevel.MEDIUM
    return RiskLevel.LOW


def _compare_desc(compare: Optional[str]) -> str:
    return {
        "gt": "超过",
        "gte": "达到或超过",
        "lt": "低于",
        "lte": "达到或低于",
    }.get(compare or "", "达到")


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


@lru_cache(maxsize=32)
def _impact_patterns(
    self_aliases: tuple[str, ...], counterparty_aliases: tuple[str, ...]
) -> tuple["re.Pattern[str]", "re.Pattern[str]", "re.Pattern[str]", "re.Pattern[str]"]:
    """按角色别名缓存权利/义务判定正则,避免每个命中重复构造。"""
    self_party = _alias_regex(self_aliases)
    counterparty = _alias_regex(counterparty_aliases)
    right_terms = r"(?:有权|可|可以|有权单方|单方|自行|无需.*同意|不经.*同意)"
    burden_terms = r"(?:不得|应当|应|必须|承担|赔偿|负责|保证|承诺|无权|不得单方)"
    return (
        re.compile(f"{self_party}.{{0,24}}{right_terms}"),
        re.compile(f"{counterparty}.{{0,24}}{right_terms}"),
        re.compile(f"{self_party}.{{0,24}}{burden_terms}"),
        re.compile(f"{counterparty}.{{0,24}}{burden_terms}"),
    )


def _party_impact_side(norm_text: str, role: ReviewRoleProfile) -> str | None:
    """Return whether a party-specific clause likely hurts self or counterparty.

    The heuristic is intentionally narrow: it only classifies explicit clauses
    that grant one party unilateral rights or impose clear obligations/liability
    on one party. Ambiguous or balanced wording remains visible for review.
    Callers pass already-normalized text (run_snapshot normalizes once per clause).
    """
    if role.perspective == ReviewPerspective.NEUTRAL:
        return None
    self_right, cp_right, self_burden, cp_burden = _impact_patterns(
        role.self_aliases, role.counterparty_aliases
    )

    self_has_right = self_right.search(norm_text) is not None
    counterparty_has_right = cp_right.search(norm_text) is not None
    self_burdened = self_burden.search(norm_text) is not None
    counterparty_burdened = cp_burden.search(norm_text) is not None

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


def _dirty_version(version: str) -> str:
    base = version.removeprefix("runtime-dirty:") or "unversioned"
    return f"runtime-dirty:{base}"
