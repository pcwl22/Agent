"""端到端冒烟测试:解析 → 规则 → (LLM降级) → 去重 → 汇总 → 报告。

不依赖 API key,验证全链路产出物结构完整。
用法: python -m eval.smoke_e2e
"""
from __future__ import annotations

import io
import sys
from pathlib import Path

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.agent import ContractReviewAgent  # noqa: E402

_SAMPLE = Path(__file__).resolve().parent.parent / "samples" / "sample_contract.txt"


def main() -> int:
    data = _SAMPLE.read_bytes()
    agent = ContractReviewAgent()
    report = agent.review(data, "sample_contract.txt")

    print("report_id :", report.report_id)
    print("contract  :", report.contract_name)
    print("clauses   :", len(report.clauses))
    print("findings  :", len(report.findings))
    print("summary   :", report.summary.model_dump())

    print("--- trace ---")
    for t in report.trace:
        dur = f"{t.duration_ms:.0f}ms" if t.duration_ms is not None else "-"
        print(f"  {t.step:14s} {dur:>8s}  {t.detail}")

    print("--- top findings (by risk) ---")
    for f in report.sorted_findings()[:6]:
        rid = f.evidence.rule_id or "-"
        print(f"  [{f.risk_level.value:6s}] {f.title}  <- "
              f"{f.evidence.source_type.value}/{rid}")

    # 结构完整性断言
    assert report.full_text, "报告缺少全文"
    assert report.clauses, "报告缺少条款"
    assert report.findings, "报告缺少发现"
    assert report.summary.total == len(report.findings), "汇总计数不一致"
    assert report.trace, "报告缺少 trace"
    print("\n[OK] 端到端产出物结构完整")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
