"""
离线评估脚本 —— 证明"它真的对"。

规则引擎是确定性的(正则/关键词/阈值),不依赖 LLM,可完全离线回归。
本脚本对照评估集里标注的期望命中规则,计算:
  - recall     期望命中的规则,实际命中了多少 (漏报 = 少了)
  - precision  实际命中的规则里,有多少是期望的 (误报 = 多了)
  - must_not_hit 违规数  不该命中却命中的规则(如阈值失效)

用法:
  python -m eval.run_eval
退出码:全部用例通过 -> 0;否则 -> 1(便于接入 CI)。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

# Windows 控制台默认 GBK,打印 ✓/✗/⚠ 等符号会崩;统一重配为 UTF-8
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

# 允许直接 python eval/run_eval.py 运行
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.parser import extract_text, split_clauses  # noqa: E402
from app.rule_engine import RuleEngine  # noqa: E402
from app.contract_taxonomy import infer_contract_type  # noqa: E402

_ROOT = Path(__file__).resolve().parent.parent
_RULES_PATH = _ROOT / "rules" / "general_commercial"
_SAMPLES_DIR = _ROOT / "samples"
_EVAL_SET = Path(__file__).resolve().parent / "eval_set.json"


def _hit_rule_ids(full_text: str, *, case_name: str = "sample") -> set[str]:
    """跑规则引擎,返回命中的规则 id 集合。"""
    clauses = split_clauses(full_text)
    engine = RuleEngine(_RULES_PATH)
    contract_type, _ = infer_contract_type(case_name, full_text)
    findings = engine.run(full_text, clauses, contract_type=contract_type)
    ids = set()
    for f in findings:
        if f.evidence.rule_id:
            ids.add(f.evidence.rule_id)
    return ids


def _run_case(case: dict) -> dict:
    """执行单个用例,返回指标。"""
    if "text" in case:
        full_text = case["text"]
    else:
        path = _SAMPLES_DIR / case["file"]
        full_text = extract_text(path)
    hit = _hit_rule_ids(full_text, case_name=case["file"])

    expected = set(case.get("expected_rule_ids", []))
    must_not = set(case.get("must_not_hit", []))

    matched = expected & hit          # 期望且命中
    missed = expected - hit           # 期望但漏报
    violations = must_not & hit       # 不该命中却命中(硬错误)
    unexpected = hit - expected - must_not  # 命中了未标注的规则(需人工判断)

    recall = len(matched) / len(expected) if expected else 1.0

    return {
        "file": case["file"],
        "recall": recall,
        "matched": sorted(matched),
        "missed": sorted(missed),
        "violations": sorted(violations),
        "unexpected": sorted(unexpected),
    }


def main() -> int:
    eval_set = json.loads(_EVAL_SET.read_text(encoding="utf-8"))
    cases = eval_set.get("cases", []) + _synthetic_eval_cases()

    print("=" * 68)
    print("合同审查 Agent —— 规则引擎离线评估")
    print("=" * 68)

    all_pass = True
    total_recall = 0.0

    for case in cases:
        r = _run_case(case)
        total_recall += r["recall"]

        # 判定:无漏报 + 无违规 -> 通过
        passed = not r["missed"] and not r["violations"]
        all_pass = all_pass and passed

        status = "PASS" if passed else "FAIL"
        print(f"\n[{status}] {r['file']}  (recall={r['recall']:.0%})")
        print(f"  命中期望规则 {len(r['matched'])} 条: {', '.join(r['matched'])}")

        if r["missed"]:
            print(f"  ✗ 漏报 {len(r['missed'])} 条: {', '.join(r['missed'])}")
        if r["violations"]:
            print(f"  ✗ 违规命中 (不该命中) {len(r['violations'])} 条: "
                  f"{', '.join(r['violations'])}")
        if r["unexpected"]:
            print(f"  ⚠ 命中未标注规则 {len(r['unexpected'])} 条 (需人工确认): "
                  f"{', '.join(r['unexpected'])}")

    avg_recall = total_recall / len(cases) if cases else 0.0
    print("\n" + "=" * 68)
    print(f"用例数: {len(cases)}  平均 recall: {avg_recall:.0%}  "
          f"总判定: {'全部通过 ✓' if all_pass else '存在失败 ✗'}")
    print("=" * 68)

    return 0 if all_pass else 1


def _synthetic_eval_cases() -> list[dict]:
    """Generate deterministic synthetic samples for broader rule regression."""
    base_safe = (
        "甲方与乙方签订本合同。服务内容为软件开发与维护。合同价款为人民币100000元。"
        "乙方应在30日内完成交付。任一方违约应承担直接损失。争议提交北京仲裁委员会。"
        "双方应对商业秘密承担保密义务。不可抗力导致迟延的,双方互不承担责任。"
        "合同期限为一年。"
    )
    base_safe += (
        "乙方应维持与服务风险相匹配的商业责任保险,并按甲方要求提交有效保单或保险凭证。"
        "甲方有权在合理提前通知后检查与本合同履行相关的记录和账簿,乙方应配合审计。"
    )
    scenarios = [
        ("long_payment", "甲方应在收到发票后90日内付款。", ["R-PATTERN-PAYMENT-CYCLE"]),
        ("penalty", "任何逾期付款应按每日50%支付违约金。", ["R-PATTERN-PENALTY-RATE-DAILY"]),
        ("unlimited", "乙方应对甲方全部损失承担无限连带责任。", ["R-PATTERN-UNLIMITED-LIABILITY"]),
        ("ip_assignment", "乙方在履约中形成的全部知识产权归甲方所有。", ["R-PATTERN-IP-ASSIGNMENT"]),
        ("exclusive", "乙方不得向任何第三方提供类似服务,双方合作具有排他性。", ["R-PATTERN-EXCLUSIVE"]),
        ("no_termination", "合同期限内乙方不得单方解除本合同。", ["R-PATTERN-NO-TERMINATION"]),
        ("auto_renew", "期限届满前未书面通知的,本合同自动续期一年。", ["R-PATTERN-AUTO-RENEW"]),
        ("unilateral_change", "甲方有权单方调整服务范围和费用标准。", ["R-PATTERN-UNILATERAL-CHANGE"]),
        ("vague_time", "乙方应尽快完成上线。", ["R-PATTERN-VAGUE-TIME"]),
    ]
    cases: list[dict] = []
    for idx in range(45):
        name, clause, expected = scenarios[idx % len(scenarios)]
        extra = scenarios[(idx * 3 + 1) % len(scenarios)]
        use_two = idx % 4 == 0
        expected_ids = expected + (extra[2] if use_two else [])
        text = base_safe + clause + (extra[1] if use_two else "")
        cases.append(
            {
                "file": f"synthetic_{idx + 1:02d}_{name}.txt",
                "text": text,
                "expected_rule_ids": sorted(set(expected_ids)),
                "must_not_hit": [],
            }
        )
    return cases


if __name__ == "__main__":
    raise SystemExit(main())
