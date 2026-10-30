"""Model classification is tenant gated and never trusts unvalidated IDs or categories."""
from __future__ import annotations

from app.agents.clause_agent import ClauseClassification, classify_clauses_with_llm
from app.config import settings
from app.llm.client import StructuredReply
from app.llm.prompt import load_prompt
from app.models import Clause


def _clause(index: int, text: str) -> Clause:
    return Clause(id=f"c-{index:03d}", index=index, text=text)


class FakeClient:
    def __init__(self, response):
        self.response = response
        self.calls = []

    def invoke_structured(self, prompt_id, variables, schema):
        self.calls.append((prompt_id, variables, schema))
        return self.response


def test_clause_classification_obeys_tenant_policy_and_key(monkeypatch):
    clauses = [_clause(1, "应在十日内付款")]
    client = FakeClient(None)
    monkeypatch.setattr(settings, "llm_tenant_policies_json", '{"tenant-a":"deny"}')
    monkeypatch.setattr(settings, "llm_api_key", "fake")
    categories, count, failed = classify_clauses_with_llm(
        clauses, tenant_id="tenant-a", client=client
    )
    assert (categories[0]["category"], count, failed) == ("付款", 0, 0)
    assert client.calls == []
    monkeypatch.setattr(settings, "llm_tenant_policies_json", '{"tenant-a":"allow_raw"}')
    monkeypatch.setattr(settings, "llm_api_key", "")
    categories, count, failed = classify_clauses_with_llm(
        clauses, tenant_id="tenant-a", client=client
    )
    assert (categories[0]["category"], count, failed) == ("付款", 0, 0)
    assert client.calls == []


def test_clause_classification_overlays_only_valid_ids(monkeypatch):
    monkeypatch.setattr(settings, "llm_api_key", "fake")
    monkeypatch.setattr(settings, "llm_tenant_policies_json", '{"tenant-a":"allow_raw"}')
    output = ClauseClassification.model_validate({"clauses": [
        {"id": "c-001", "category": "违约"},
        {"id": "made-up", "category": "保密"},
        {"id": "c-001", "category": "主体"},
        {"id": "c-002", "category": "交付"},
    ]})
    client = FakeClient(StructuredReply(parsed=output, error=None, raw_text=""))
    categories, count, failed = classify_clauses_with_llm(
        [_clause(1, "付款时间"), _clause(2, "服务范围")], tenant_id="tenant-a", client=client
    )
    assert [item["category"] for item in categories] == ["违约", "交付"]
    assert (count, failed) == (2, 0)
    assert client.calls[0][0] == "clause_classify"
    assert "付款时间" in client.calls[0][1]["clauses_json"]
    assert load_prompt("clause_classify").version == "clause-classify-v1"


def test_clause_classification_falls_back_on_bad_response(monkeypatch):
    monkeypatch.setattr(settings, "llm_api_key", "fake")
    monkeypatch.setattr(settings, "llm_tenant_policies_json", '{"tenant-a":"allow_raw"}')
    client = FakeClient(StructuredReply(parsed=None, error="invalid", raw_text=""))
    categories, count, failed = classify_clauses_with_llm(
        [_clause(1, "付款时间")], tenant_id="tenant-a", client=client
    )
    assert (categories[0]["category"], count, failed) == ("付款", 0, 1)


def test_clause_classification_batches_and_respects_budget(monkeypatch):
    monkeypatch.setattr(settings, "llm_api_key", "fake")
    monkeypatch.setattr(settings, "llm_tenant_policies_json", '{"tenant-a":"allow_raw"}')
    monkeypatch.setattr(settings, "llm_max_review_clauses", 9)
    client = FakeClient(StructuredReply(
        parsed=ClauseClassification(clauses=[]), error=None, raw_text=""
    ))
    categories, count, failed = classify_clauses_with_llm(
        [_clause(index, "未归类") for index in range(10)], tenant_id="tenant-a", client=client
    )
    assert len(categories) == 10
    assert (count, failed) == (0, 2)
    assert len(client.calls) == 2
