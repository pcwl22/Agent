"""LLM 连通性冒烟测试:单条款真实调用 DeepSeek。"""
from __future__ import annotations

import sys
import io
from pathlib import Path

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.llm_reviewer import LLMReviewer  # noqa: E402
from app.models import Clause  # noqa: E402

# 一个明显有问题的条款:单方变更 + 无条件配合
clause = Clause(
    id="c-test",
    index=0,
    heading="第五条 合同变更",
    text="甲方有权根据业务需要随时单方变更服务内容与交付标准，乙方应无条件配合。本合同的最终解释权归甲方所有。",
)

reviewer = LLMReviewer()
print("enabled:", reviewer._enabled)
print("calling DeepSeek...")
findings = reviewer.review_clause(clause)
print(f"findings: {len(findings)}")
for f in findings:
    print(f"  [{f.risk_level.value}] {f.title}")
    print(f"      detail: {f.detail}")
    print(f"      suggestion: {f.suggestion}")
    print(f"      quote: {f.evidence.quote}")
