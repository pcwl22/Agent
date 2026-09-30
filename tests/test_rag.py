"""Knowledge isolation, idempotent ingestion and grounded review contracts."""
from __future__ import annotations

from dataclasses import asdict
import json
import os
import uuid

import pytest

from app.agent import ContractReviewAgent
from app.agents.clause_agent import classify_clauses
from app.config import Settings, settings
from app.llm.client import StructuredReply
from app.models import Clause, ReviewPerspective, ReviewReport
from app.rag.indexer import ingest_directory
from app.rag.judge import GroundedReview, judge_clause
from app.rag.loader import load_documents
from app.rag.retriever import KnowledgeRetriever
from app.rag.vector_store import KnowledgeChunk, KnowledgeHit, MemoryVectorStore, MilvusStore


class FakeEmbeddings:
    def __init__(self):
        self.queries = []

    def get_query_embedding(self, text):
        self.queries.append(text)
        return [1.0, 0.0, 0.0, 0.0]

    def get_text_embedding_batch(self, texts):
        return [[1.0, 0.0, 0.0, 0.0] for _ in texts]


def test_default_rag_budget_allows_a_lower_parser_clause_limit():
    Settings(_env_file=None, max_contract_clauses=10).validate_security()


def chunk(identity, *, tenant="tenant-a", category="付款", text="付款周期不得超过90天。"):
    return KnowledgeChunk(identity, f"{tenant}:policy", "企业付款制度", category, "付款周期", tenant, text,
                          ("R-PATTERN-PAYMENT-CYCLE",))


def populated_store(store=None):
    store = store or MemoryVectorStore()
    for identity, tenant, category in [("a", "tenant-a", "付款"), ("b", "tenant-b", "付款"),
                                       ("shared", "global", "通用"), ("unrelated", "tenant-a", "保密")]:
        item = chunk(identity, tenant=tenant, category=category)
        # Different files within the same tenant.
        item = KnowledgeChunk(**{**asdict(item), "source_id": identity})
        store.replace_source(identity, [item], [[1.0, 0.0, 0.0, 0.0]])
    return store


def test_retrieval_filters_tenant_and_category_before_top_k():
    retriever = KnowledgeRetriever(embedder=FakeEmbeddings(), store=populated_store())
    hits = retriever.retrieve("付款", tenant_id="tenant-a", categories=["付款"], top_k=10)
    assert {hit.id for hit in hits} == {"a", "shared"}
    hits = retriever.retrieve("付款", tenant_id="tenant-b", categories=["付款"], top_k=10)
    assert {hit.id for hit in hits} == {"b", "shared"}


@pytest.mark.parametrize("heading,text,expected", [
    ("付款", "甲方应在收到发票后120日内付款。", "付款"),
    (None, "甲方应在收到发票后120日内付款。", "付款"),
    ("违约责任", "甲方逾期付款时应支付违约金。", "违约"),
    ("当事人", "甲方公司与乙方公司签署本合同。", "主体"),
])
def test_clause_categories_prioritize_heading_and_obligation(heading, text, expected):
    clause = Clause(id="c", index=0, heading=heading, text=text, char_start=0, char_end=len(text))
    assert classify_clauses([clause])[0]["category"] == expected


def test_retrieval_rechecks_untrusted_store_results():
    class BadStore:
        def search(self, *args, **kwargs):
            return [KnowledgeHit("stolen", "secret", "付款", "private", "tenant-b", "private text", 1.0)]
    retriever = KnowledgeRetriever(embedder=FakeEmbeddings(), store=BadStore())
    assert retriever.retrieve("付款", tenant_id="tenant-a", categories=["付款"]) == []


def test_deny_policy_blocks_embeddings_before_sending_text(monkeypatch):
    monkeypatch.setattr(settings, "llm_tenant_policies_json", '{"tenant-a":"deny"}')
    embeddings = FakeEmbeddings()
    retriever = KnowledgeRetriever(embedder=embeddings, store=MemoryVectorStore())
    with pytest.raises(RuntimeError, match="policy"):
        retriever.retrieve("private contract", tenant_id="tenant-a", categories=[])
    assert embeddings.queries == []


def test_ingestion_is_idempotent_replaces_stale_chunks_and_keeps_other_tenants(tmp_path):
    path = tmp_path / "policy.md"
    path.write_text("# 付款制度\n\n付款周期不得超过90天。", encoding="utf-8")
    store = MemoryVectorStore()
    kwargs = dict(categories={"policy.md": "付款"}, embedder=FakeEmbeddings(), store=store)
    first = ingest_directory(tmp_path, tenant_id="tenant-a", **kwargs)
    assert first > 0
    assert ingest_directory(tmp_path, tenant_id="tenant-a", **kwargs) == first
    assert len(store._items) == first
    ingest_directory(tmp_path, tenant_id="tenant-b", **kwargs)
    path.write_text("# 新付款制度\n\n付款周期不得超过30天。", encoding="utf-8")
    ingest_directory(tmp_path, tenant_id="tenant-a", **kwargs)
    a = store.search([1, 0, 0, 0], allowed_tenants=("tenant-a",), categories=(), top_k=20)
    b = store.search([1, 0, 0, 0], allowed_tenants=("tenant-b",), categories=(), top_k=20)
    assert all("90天" not in hit.text for hit in a)
    assert any("90天" in hit.text for hit in b)
    assert all(hit.section == "新付款制度" for hit in a)
    path.write_text("", encoding="utf-8")
    assert ingest_directory(tmp_path, tenant_id="tenant-a", **kwargs) == 0
    assert store.search([1, 0, 0, 0], allowed_tenants=("tenant-a",), categories=(), top_k=20) == []
    assert store.search([1, 0, 0, 0], allowed_tenants=("tenant-b",), categories=(), top_k=20)


def test_loader_reads_docx_and_does_not_trust_document_tenant(tmp_path):
    from docx import Document
    document = Document()
    document.add_heading("付款制度", 1)
    document.add_paragraph("付款期限为30天。")
    document.save(tmp_path / "policy.docx")
    documents = load_documents(tmp_path, tenant_id="tenant-a")
    assert documents and all(item.metadata["tenant_id"] == "tenant-a" for item in documents)
    assert all(item.metadata["source"] == "policy.docx" for item in documents)


def test_loader_does_not_index_a_heading_as_substantive_evidence(tmp_path):
    (tmp_path / "policy.md").write_text("# 企业制度\n\n## 付款\n\n付款周期不得超过90天。", encoding="utf-8")
    documents = load_documents(tmp_path, tenant_id="tenant-a")
    assert len(documents) == 1
    assert documents[0].metadata["section"] == "付款"
    assert "90天" in documents[0].get_content()


def test_memory_source_replacement_can_clear_empty_file():
    store = MemoryVectorStore()
    item = chunk("a")
    store.replace_source(item.source_id, [item], [[1, 0, 0, 0]])
    store.replace_source(item.source_id, [], [])
    assert store.search([1, 0, 0, 0], allowed_tenants=("tenant-a",), categories=(), top_k=3) == []


class FakeJudge:
    def __init__(self, *, bad_id=False, bad_quote=False, fail=False):
        self.calls = []
        self.bad_id, self.bad_quote, self.fail = bad_id, bad_quote, fail

    def invoke_structured(self, prompt_id, variables, schema):
        if self.fail:
            raise TimeoutError("simulated provider failure")
        context = json.loads(variables["context_json"])
        self.calls.append((prompt_id, context))
        document = context["documents"][0]
        output = GroundedReview.model_validate({"findings": [{
            "finding_type": "unfavorable", "risk_level": "medium", "title": "付款周期超过示例制度",
            "detail": "付款期限需要复核", "suggestion": "协商缩短付款周期",
            "quote": "不存在的条款" if self.bad_quote else context["clause"]["text"],
            "citations": [{"document_id": "invented" if self.bad_id else document["document_id"],
                           "excerpt": document["text"][:100]}],
        }]})
        return StructuredReply(output, None, "", 20, 10)


def clause_and_documents():
    clause = Clause(id="c-1", index=0, text="甲方应在收到发票后120日内付款。", char_start=0, char_end=22)
    document = KnowledgeHit("a", "企业付款制度", "付款", "付款周期", "tenant-a", "付款周期不得超过90天。", 1.0)
    return clause, [asdict(document)]


@pytest.mark.parametrize("bad_id,bad_quote", [(True, False), (False, True)])
def test_judge_rejects_fabricated_citation_or_contract_quote(monkeypatch, bad_id, bad_quote):
    monkeypatch.setattr(settings, "rag_llm_enabled", True)
    clause, documents = clause_and_documents()
    findings, stats = judge_clause(clause, documents, tenant_id="tenant-a", perspective="neutral",
                                  client=FakeJudge(bad_id=bad_id, bad_quote=bad_quote))
    assert findings == [] and stats["invalid_citations"] == 1


def test_judge_uses_only_current_tenant_and_global_documents(monkeypatch):
    monkeypatch.setattr(settings, "rag_llm_enabled", True)
    clause, documents = clause_and_documents()
    documents.append({**documents[0], "id": "private-b", "tenant_id": "tenant-b", "text": "private"})
    client = FakeJudge()
    findings, stats = judge_clause(clause, documents, tenant_id="tenant-a", perspective=ReviewPerspective.PARTY_B, client=client)
    assert len(findings) == 1 and stats["reviewed"] == 1
    assert findings[0].legal_basis[0].source == "企业付款制度"
    assert findings[0].review_status.value == "pending"
    assert {item["document_id"] for item in client.calls[0][1]["documents"]} == {"a"}


def test_judge_opt_in_and_tenant_policy_are_required(monkeypatch):
    clause, documents = clause_and_documents()
    client = FakeJudge()
    assert judge_clause(clause, documents, tenant_id="tenant-a", perspective="neutral", client=client)[0] == []
    monkeypatch.setattr(settings, "rag_llm_enabled", True)
    monkeypatch.setattr(settings, "llm_tenant_policies_json", '{"tenant-a":"deny"}')
    assert judge_clause(clause, documents, tenant_id="tenant-a", perspective="neutral", client=client)[0] == []
    assert client.calls == []


def review_with_retriever(monkeypatch, *, retriever=None, client=None):
    agent = ContractReviewAgent(tenant_id="tenant-a")
    agent.llm_reviewer.review_clauses = lambda *_args, **_kwargs: ([], {"degraded": False})
    agent.rag_retriever = retriever or KnowledgeRetriever(embedder=FakeEmbeddings(), store=populated_store())
    agent.rag_judge_client = client
    return agent.review("第一条 付款\n甲方应在收到发票后120日内付款。双方应按合同约定履行交付和验收义务。".encode(), "合同.txt")


def test_risk_subgraph_preserves_grounded_basis_through_merge_and_serialization(monkeypatch):
    monkeypatch.setattr(settings, "rag_llm_enabled", True)
    client = FakeJudge()
    report = review_with_retriever(monkeypatch, client=client)
    payment = [item for item in report.findings if item.evidence.rule_id == "R-PATTERN-PAYMENT-CYCLE"]
    assert payment and payment[0].legal_basis
    assert client.calls and any(item.step == "rag_judgment" for item in report.trace)
    reloaded = ReviewReport.model_validate_json(report.model_dump_json())
    assert reloaded.schema_version == "1.4"
    assert reloaded.findings == report.findings


def test_retrieval_failure_degrades_without_losing_rule_findings(monkeypatch):
    class FailedRetriever:
        def retrieve(self, *args, **kwargs):
            raise ConnectionError("Milvus offline")
    report = review_with_retriever(monkeypatch, retriever=FailedRetriever())
    assert "RAG_UNAVAILABLE" in report.error_codes
    assert report.pipeline_status.value == "degraded"
    assert report.rule_engine_executed and report.findings


def test_model_failure_keeps_original_rule_and_llm_review(monkeypatch):
    monkeypatch.setattr(settings, "rag_llm_enabled", True)
    report = review_with_retriever(monkeypatch, client=FakeJudge(fail=True))
    assert "RAG_JUDGMENT_FAILED" in report.error_codes
    assert report.rule_engine_executed and report.findings
    assert any(step.step == "llm_review" and step.status == "success" for step in report.trace)


def test_old_report_deserializes_without_legal_basis():
    report = ReviewReport.model_validate({"report_id": "old", "contract_name": "old", "full_text": "text"})
    assert report.schema_version == "1.1"


@pytest.mark.skipif(not os.getenv("TEST_MILVUS_URI"), reason="Set TEST_MILVUS_URI for isolated Milvus integration")
def test_real_milvus_filters_tenants_and_replaces_source():
    collection = f"phase3_test_{uuid.uuid4().hex}"
    store = MilvusStore(uri=os.environ["TEST_MILVUS_URI"], collection_name=collection)
    try:
        populated_store(store)
        retriever = KnowledgeRetriever(embedder=FakeEmbeddings(), store=store)
        hits = retriever.retrieve("付款", tenant_id="tenant-a", categories=["付款"], top_k=10)
        assert {hit.id for hit in hits} == {"a", "shared"}
        replacement = KnowledgeChunk(**{**asdict(chunk("new-a")), "source_id": "a"})
        store.replace_source("a", [replacement], [[1, 0, 0, 0]])
        hits = retriever.retrieve("付款", tenant_id="tenant-a", categories=["付款"], top_k=10)
        assert {hit.id for hit in hits} == {"new-a", "shared"}
        store.replace_source("a", [], [])
        hits = retriever.retrieve("付款", tenant_id="tenant-a", categories=["付款"], top_k=10)
        assert {hit.id for hit in hits} == {"shared"}
    finally:
        if store._store is not None:
            store._store.client.drop_collection(collection)


@pytest.mark.skipif(not os.getenv("TEST_MILVUS_URI"), reason="Set TEST_MILVUS_URI for isolated Milvus integration")
def test_real_milvus_ingestion_and_full_contract_review(monkeypatch):
    collection = f"phase3_test_{uuid.uuid4().hex}"
    store = MilvusStore(uri=os.environ["TEST_MILVUS_URI"], collection_name=collection)
    try:
        from pathlib import Path
        manifest = json.loads(Path("knowledge/manifest.json").read_text(encoding="utf-8"))
        count = ingest_directory("knowledge", tenant_id="global", embedder=FakeEmbeddings(), store=store,
                                 categories=manifest["categories"], source_rules=manifest["source_rules"])
        assert count > 0
        # Include all matching examples with the deterministic test embedding.
        monkeypatch.setattr(settings, "rag_top_k", 20)
        report = review_with_retriever(monkeypatch, retriever=KnowledgeRetriever(embedder=FakeEmbeddings(), store=store))
        payment = [item for item in report.findings if item.evidence.rule_id == "R-PATTERN-PAYMENT-CYCLE"]
        assert payment and any(basis.source == "company_policy/payment.md" for basis in payment[0].legal_basis)
        assert "RAG_UNAVAILABLE" not in report.error_codes
    finally:
        if store._store is not None:
            store._store.client.drop_collection(collection)
