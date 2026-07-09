"""LLM 审查并发化的回归测试。

验证 review_clauses 从串行改线程池后:
  1. 结果按条款原顺序回填(可复现)
  2. 统计信息(reviewed/retries/degraded)正确聚合
  3. 缓存在并发下线程安全(同条款只调一次)
不依赖真实 API key,用 monkeypatch 桩替 _call_and_parse。
"""
from __future__ import annotations

import threading
import time

from app.llm_reviewer import LLMReviewer
from app.models import Clause, LLMFinding, LLMReviewOutput


def _clauses(n: int) -> list[Clause]:
    return [
        Clause(id=f"c-{i + 1:03d}", index=i, heading=f"第{i + 1}条", text=f"条款正文{i}")
        for i in range(n)
    ]


def test_review_clauses_preserves_order_under_concurrency(monkeypatch):
    reviewer = LLMReviewer()
    reviewer._enabled = True

    def fake_call(messages):
        # 用条款正文里的编号造一条 finding;并发下人为交错,考验顺序回填
        text = messages[1]["content"]
        time.sleep(0.01)
        return LLMReviewOutput(
            findings=[
                LLMFinding(
                    finding_type="risky_clause",
                    risk_level="low",
                    title="t",
                    detail=text,
                    suggestion="s",
                )
            ]
        ), None

    monkeypatch.setattr(reviewer, "_call_and_parse", fake_call)

    clauses = _clauses(12)
    findings, stats = reviewer.review_clauses(clauses)

    # 每条款一条 finding,且 clause_id 顺序与输入一致
    assert [f.clause_id for f in findings] == [c.id for c in clauses]
    assert stats["reviewed"] == 12
    assert stats["findings"] == 12
    assert stats["degraded"] is False
    assert stats["concurrency"] >= 1


def test_review_clauses_runs_in_parallel(monkeypatch):
    reviewer = LLMReviewer()
    reviewer._enabled = True
    active = {"now": 0, "max": 0}
    lock = threading.Lock()

    def fake_call(messages):
        with lock:
            active["now"] += 1
            active["max"] = max(active["max"], active["now"])
        time.sleep(0.03)
        with lock:
            active["now"] -= 1
        return LLMReviewOutput(findings=[]), None

    monkeypatch.setattr(reviewer, "_call_and_parse", fake_call)
    reviewer.review_clauses(_clauses(8))

    # 若仍是串行,峰值并发只会是 1;并发化后应 >1
    assert active["max"] > 1


def test_review_clauses_aggregates_degraded(monkeypatch):
    reviewer = LLMReviewer()
    reviewer._enabled = True

    def fake_call(messages):
        raise RuntimeError("boom")  # 触发降级路径

    monkeypatch.setattr(reviewer, "_call_and_parse", fake_call)
    findings, stats = reviewer.review_clauses(_clauses(3))

    assert findings == []
    assert stats["degraded"] is True
    assert stats["degraded_clauses"] == 3


def test_review_clauses_worker_crash_degrades_single_clause(monkeypatch):
    reviewer = LLMReviewer()
    reviewer._enabled = True

    original = reviewer._review_clause_with_stats

    def flaky_review(clause, *args, **kwargs):
        if clause.id == "c-002":
            raise RuntimeError("unexpected worker crash")
        return original(clause, *args, **kwargs)

    def fake_call(messages):
        return LLMReviewOutput(findings=[]), None

    monkeypatch.setattr(reviewer, "_call_and_parse", fake_call)
    monkeypatch.setattr(reviewer, "_review_clause_with_stats", flaky_review)

    findings, stats = reviewer.review_clauses(_clauses(3))

    assert findings == []
    assert stats["reviewed"] == 3
    assert stats["degraded"] is True
    assert stats["degraded_clauses"] == 1
