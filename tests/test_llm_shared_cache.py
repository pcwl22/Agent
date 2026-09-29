"""Cross-instance LLM cache keeps tenant boundaries and degrades safely."""
from __future__ import annotations

from app.cache.redis_client import RuntimeCache
from app.config import settings
from app.llm_reviewer import LLMReviewer
from app.models import Clause, LLMFinding, LLMReviewOutput


def _clause() -> Clause:
    return Clause(
        id="clause-1",
        index=0,
        heading="付款",
        text="双方约定签约后支付全部价款，但未约定具体付款日期及违约责任。",
    )


def _output() -> LLMReviewOutput:
    return LLMReviewOutput(
        findings=[
            LLMFinding(
                finding_type="ambiguous",
                risk_level="medium",
                title="付款期限不明",
                detail="未明确付款日期",
                suggestion="约定具体日期",
                quote="未约定具体付款日期",
            )
        ]
    )


def test_shared_cache_reuses_validated_output_only_within_tenant(monkeypatch):
    shared = RuntimeCache()
    monkeypatch.setattr(settings, "redis_url", "redis://configured")
    monkeypatch.setattr(settings, "llm_cache_ttl_seconds", 60)
    monkeypatch.setattr("app.llm_reviewer.get_runtime_cache", lambda: shared)

    first = LLMReviewer(tenant_id="tenant-a")
    first._enabled = True
    monkeypatch.setattr(first, "_call_and_parse", lambda _messages: (_output(), None))
    original, _ = first._review_clause_with_stats(_clause())

    second = LLMReviewer(tenant_id="tenant-a")
    second._enabled = True
    monkeypatch.setattr(second, "_call_and_parse", lambda _messages: (_ for _ in ()).throw(
        AssertionError("shared cache miss")
    ))
    reused, stats = second._review_clause_with_stats(_clause())
    assert stats["cached"] is True
    assert reused == original
    assert all("tenant-a" not in key and "付款" not in key for key in shared._items)

    other = LLMReviewer(tenant_id="tenant-b")
    other._enabled = True
    called = []
    monkeypatch.setattr(other, "_call_and_parse", lambda _messages: (called.append(True) or _output(), None))
    _, stats = other._review_clause_with_stats(_clause())
    assert called == [True]
    assert not stats.get("cached")


def test_shared_cache_expiry_and_failure_fall_back_to_model(monkeypatch):
    shared = RuntimeCache()
    now = [100.0]
    monkeypatch.setattr("app.cache.redis_client.time.monotonic", lambda: now[0])
    monkeypatch.setattr(settings, "redis_url", "redis://configured")
    monkeypatch.setattr(settings, "llm_cache_ttl_seconds", 1)
    monkeypatch.setattr("app.llm_reviewer.get_runtime_cache", lambda: shared)

    calls = []
    for moment in (100.0, 102.0):
        now[0] = moment
        reviewer = LLMReviewer(tenant_id="tenant-a")
        reviewer._enabled = True
        monkeypatch.setattr(
            reviewer, "_call_and_parse", lambda _messages: (calls.append(True) or _output(), None)
        )
        reviewer._review_clause_with_stats(_clause())
    assert len(calls) == 2

    monkeypatch.setattr(shared, "get_json", lambda _key: (_ for _ in ()).throw(RuntimeError()))
    monkeypatch.setattr(shared, "set_json", lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError()))
    reviewer = LLMReviewer(tenant_id="tenant-a")
    reviewer._enabled = True
    monkeypatch.setattr(
        reviewer, "_call_and_parse", lambda _messages: (calls.append(True) or _output(), None)
    )
    findings, stats = reviewer._review_clause_with_stats(_clause())
    assert findings and len(calls) == 3 and not stats["degraded"]


def test_runtime_cache_sends_json_to_configured_redis_with_ttl():
    calls = []
    values = {}

    class RedisStub:
        def setex(self, key, ttl, value):
            calls.append((key, ttl))
            values[key] = value

        def get(self, key):
            return values.get(key)

    cache = RuntimeCache()
    cache._client = RedisStub()
    cache.set_json("llm_review:example", {"findings": []}, ttl_seconds=45)

    assert calls == [("llm_review:example", 45)]
    assert cache.get_json("llm_review:example") == {"findings": []}
