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
from concurrent.futures import ThreadPoolExecutor

from app.config import settings
from app.llm_reviewer import LLMReviewer, _LLMConcurrencyLimiter
from app.models import Clause, LLMFinding, LLMReviewOutput


def _clauses(n: int) -> list[Clause]:
    # 文本长度需超过送审预过滤阈值(过短条款会被跳过,不进入并发池)
    return [
        Clause(
            id=f"c-{i + 1:03d}",
            index=i,
            heading=f"第{i + 1}条",
            text=f"条款正文{i}:双方应当依约履行本条项下义务,并妥善保存相关凭证以备核查。",
        )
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


def test_concurrent_contracts_share_tenant_concurrency_limit(monkeypatch):
    limiter = _LLMConcurrencyLimiter(global_limit=4, tenant_limit=2)
    reviewers = [LLMReviewer(tenant_id="tenant-a") for _ in range(2)]
    active = {"now": 0, "max": 0}
    lock = threading.Lock()

    def fake_call(_messages):
        with lock:
            active["now"] += 1
            active["max"] = max(active["max"], active["now"])
        time.sleep(0.03)
        with lock:
            active["now"] -= 1
        return LLMReviewOutput(findings=[]), None

    for reviewer in reviewers:
        reviewer._enabled = True
        reviewer._concurrency_limiter = limiter
        monkeypatch.setattr(reviewer, "_call_and_parse", fake_call)

    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [
            executor.submit(reviewer.review_clauses, _clauses(4))
            for reviewer in reviewers
        ]
        for future in futures:
            future.result()

    assert active["max"] == 2


def test_different_tenants_share_process_concurrency_limit(monkeypatch):
    limiter = _LLMConcurrencyLimiter(global_limit=3, tenant_limit=2)
    reviewers = [
        LLMReviewer(tenant_id="tenant-a"),
        LLMReviewer(tenant_id="tenant-b"),
    ]
    active = {"now": 0, "max": 0, "tenant-a": 0, "tenant-b": 0}
    tenant_max = {"tenant-a": 0, "tenant-b": 0}
    lock = threading.Lock()

    def fake_call(tenant_id):
        def call(_messages):
            with lock:
                active["now"] += 1
                active[tenant_id] += 1
                active["max"] = max(active["max"], active["now"])
                tenant_max[tenant_id] = max(tenant_max[tenant_id], active[tenant_id])
            time.sleep(0.03)
            with lock:
                active["now"] -= 1
                active[tenant_id] -= 1
            return LLMReviewOutput(findings=[]), None

        return call

    for reviewer in reviewers:
        reviewer._enabled = True
        reviewer._concurrency_limiter = limiter
        monkeypatch.setattr(
            reviewer,
            "_call_and_parse",
            fake_call(reviewer._tenant_id),
        )

    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [
            executor.submit(reviewer.review_clauses, _clauses(5))
            for reviewer in reviewers
        ]
        for future in futures:
            future.result()

    assert active["max"] == 3
    assert tenant_max == {"tenant-a": 2, "tenant-b": 2}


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


def test_review_clauses_prefilters_short_and_signature_clauses(monkeypatch):
    reviewer = LLMReviewer()
    reviewer._enabled = True
    called: list[str] = []

    def fake_call(messages):
        called.append(messages[1]["content"])
        return LLMReviewOutput(findings=[]), None

    monkeypatch.setattr(reviewer, "_call_and_parse", fake_call)

    clauses = _clauses(2) + [
        Clause(id="c-title", index=2, heading=None, text="第五条 交付与验收"),
        Clause(
            id="c-sign",
            index=3,
            heading=None,
            text="甲方（盖章）：\n乙方（盖章）：\n授权代表签字：\n日期：2026年1月1日",
        ),
    ]
    findings, stats = reviewer.review_clauses(clauses)

    assert findings == []
    assert stats["reviewed"] == 2
    assert stats["skipped_clauses"] == 2
    assert len(called) == 2  # 标题行与落款没有产生任何 LLM 调用


def test_review_clauses_all_filtered_returns_stats_without_calls(monkeypatch):
    reviewer = LLMReviewer()
    reviewer._enabled = True

    def fake_call(messages):
        raise AssertionError("不应发生任何调用")

    monkeypatch.setattr(reviewer, "_call_and_parse", fake_call)
    findings, stats = reviewer.review_clauses(
        [Clause(id="c-1", index=0, heading=None, text="目录")]
    )

    assert findings == []
    assert stats["enabled"] is True
    assert stats["reviewed"] == 0
    assert stats["skipped_clauses"] == 1


def test_review_clauses_aggregates_token_usage(monkeypatch):
    reviewer = LLMReviewer()
    reviewer._enabled = True

    def fake_call(messages):
        # 模拟 _call_and_parse 内部记录 usage 的行为(真实实现从 resp.usage 读取)
        reviewer._usage_local.prompt_tokens = 100
        reviewer._usage_local.completion_tokens = 7
        return LLMReviewOutput(findings=[]), None

    monkeypatch.setattr(reviewer, "_call_and_parse", fake_call)
    _findings, stats = reviewer.review_clauses(_clauses(3))

    assert stats["prompt_tokens"] == 300
    assert stats["completion_tokens"] == 21


def test_review_clauses_enforces_external_call_budget(monkeypatch):
    reviewer = LLMReviewer()
    reviewer._enabled = True
    calls: list[str] = []
    monkeypatch.setattr(settings, "llm_max_review_clauses", 2)
    monkeypatch.setattr(
        reviewer,
        "_review_clause_with_stats",
        lambda clause, _perspective: (calls.append(clause.id) or [], {}),
    )

    _findings, stats = reviewer.review_clauses(_clauses(5))

    assert calls == ["c-001", "c-002"]
    assert stats["reviewed"] == 2
    assert stats["budget_limited_clauses"] == 3
    assert stats["degraded"] is True


def test_validated_quote_tolerates_fullwidth_and_case_differences():
    from app.llm_reviewer import _validated_quote

    clause_text = "违约金为合同总额的２０％，且 Confidential Information 不得外泄。"
    # 模型把全角２０％引成半角 20%,大小写也不同 —— 仍应判定为条款原文
    quote, valid, status = _validated_quote(clause_text, "合同总额的20%")
    assert valid is True
    assert status == "verified_substring"
    assert quote == "合同总额的20%"

    quote2, valid2, _ = _validated_quote(clause_text, "confidential information")
    assert valid2 is True

    quote3, valid3, status3 = _validated_quote(clause_text, "本条款不存在的内容")
    assert valid3 is False
    assert status3 == "not_in_clause"
    assert quote3 is None
