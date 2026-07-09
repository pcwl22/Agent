"""
规则匹配诊断 —— 把规则引擎跑在真实合同上,量化命中/漏检/误报。

用途:
    规则改进的度量闭环。每次改规则/引擎后重跑,对比:
      - 每条规则命中次数(找出"从不命中"的死规则)
      - 每份合同的类型识别结果(找出类型误判)
      - 每份合同产出的 Finding 数(找出误报聚集)

不依赖 LLM / API key,纯确定性,可反复运行。

    python -m eval.diagnose_rules                # 跑默认真实合同语料
    python -m eval.diagnose_rules --json out.json  # 额外输出机器可读结果
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

# 保证以 utf-8 输出,避免 Windows 控制台 gbk 乱码
try:  # pragma: no cover - 运行环境相关
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:  # noqa: BLE001
    pass

from app import parser
from app.contract_taxonomy import infer_contract_type
from app.rule_engine import RuleEngine

_ROOT = Path(__file__).resolve().parent.parent
_RULES = _ROOT / "rules" / "general_commercial"
_DEFAULT_CORPUS = _ROOT / "tests" / "fixtures" / "contracts" / "real"

_SUPPORTED = {".txt", ".md", ".pdf", ".docx", ".doc"}


def _iter_contracts(corpus: Path):
    for path in sorted(corpus.iterdir()):
        if path.suffix.lower() in _SUPPORTED and path.is_file():
            yield path


def diagnose(corpus: Path) -> dict:
    engine = RuleEngine(_RULES)
    all_rule_ids = [r.get("id", "") for r in engine.rules]

    rule_hits: Counter = Counter()
    per_contract: list[dict] = []
    type_counter: Counter = Counter()

    for path in _iter_contracts(corpus):
        try:
            text = parser.extract_text(path)
        except Exception as e:  # noqa: BLE001
            per_contract.append({"file": path.name, "error": f"{type(e).__name__}: {e}"})
            continue
        clauses = parser.split_clauses(text)
        code, label = infer_contract_type(path.name, text)
        type_counter[f"{label} ({code})"] += 1
        findings = engine.run(text, clauses, contract_type=code)

        hit_ids = Counter(f.evidence.rule_id for f in findings if f.evidence.rule_id)
        for rid, n in hit_ids.items():
            rule_hits[rid] += n

        per_contract.append(
            {
                "file": path.name,
                "type_code": code,
                "type_label": label,
                "clauses": len(clauses),
                "findings": len(findings),
                "by_rule": dict(hit_ids),
            }
        )

    never = [rid for rid in all_rule_ids if rule_hits[rid] == 0]
    return {
        "corpus": str(corpus),
        "contracts": len(per_contract),
        "total_rules": len(all_rule_ids),
        "rules_fired": len(all_rule_ids) - len(never),
        "rules_never_fired": never,
        "total_findings": sum(rule_hits.values()),
        "rule_hits": dict(rule_hits.most_common()),
        "type_distribution": dict(type_counter),
        "per_contract": per_contract,
    }


def _print_report(rep: dict) -> None:
    print("=" * 70)
    print(f"语料: {rep['corpus']}  合同数: {rep['contracts']}")
    print(
        f"规则总数: {rep['total_rules']}  "
        f"曾命中: {rep['rules_fired']}  "
        f"从不命中: {len(rep['rules_never_fired'])}  "
        f"总命中数: {rep['total_findings']}"
    )
    print("-" * 70)
    print("每份合同:")
    for c in rep["per_contract"]:
        if "error" in c:
            print(f"  ✗ {c['file']}: {c['error']}")
            continue
        print(
            f"  {c['file'][:28]:<30} 类型={c['type_label']:<10} "
            f"条款={c['clauses']:>3} 发现={c['findings']:>3}"
        )
    print("-" * 70)
    print("规则命中次数(降序):")
    for rid, n in rep["rule_hits"].items():
        print(f"  {n:>4}  {rid}")
    print("-" * 70)
    print(f"从不命中的规则 ({len(rep['rules_never_fired'])}):")
    for rid in rep["rules_never_fired"]:
        print(f"  ·  {rid}")
    print("=" * 70)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--corpus", default=str(_DEFAULT_CORPUS))
    ap.add_argument("--json", default="")
    args = ap.parse_args()

    rep = diagnose(Path(args.corpus))
    _print_report(rep)
    if args.json:
        Path(args.json).write_text(
            json.dumps(rep, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        print(f"[machine-readable] {args.json}")


if __name__ == "__main__":
    main()
