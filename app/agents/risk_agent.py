"""Risk subgraph: rules, tenant-scoped retrieval, verified basis, LLM, merge."""
from __future__ import annotations

from dataclasses import asdict
from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph

from app.agents.base import BaseAgent
from app.config import settings
from app.graph.state import ClauseRetrieval, ContractState
from app.logger import get_logger
from app.models import LegalBasis, TraceStep
from app.rag.retriever import KnowledgeRetriever
from app.rag.judge import judge_clause


logger = get_logger(__name__)


class _RiskFlow(TypedDict):
    payload: ContractState


class RiskAgent(BaseAgent):
    name = "risk_agent"

    def __init__(self, review_agent: Any, *, store: Any = None, retriever: Any = None) -> None:
        super().__init__(review_agent, store=store)
        self.retriever = retriever
        graph = StateGraph(_RiskFlow)
        graph.add_node("rule_tool", self._rule_tool)
        graph.add_node("rag_tool", self._rag_tool)
        graph.add_node("basis_tool", self._basis_tool)
        graph.add_node("llm_review", self._llm_tool)
        graph.add_node("llm_judge", self._judge_tool)
        graph.add_node("merge", self._merge_tool)
        graph.add_node("summarize", self._summarize_tool)
        graph.add_edge(START, "rule_tool")
        graph.add_edge("rule_tool", "rag_tool")
        graph.add_edge("rag_tool", "basis_tool")
        graph.add_edge("basis_tool", "llm_review")
        graph.add_edge("llm_review", "llm_judge")
        graph.add_edge("llm_judge", "merge")
        graph.add_edge("merge", "summarize")
        graph.add_edge("summarize", END)
        self.graph: Any = graph.compile()

    def run(self, state: ContractState) -> ContractState:
        result = self.graph.invoke({"payload": state})["payload"]
        return {**result, "risks": result["merged"]}

    def _rule_tool(self, state: _RiskFlow) -> _RiskFlow:
        return {"payload": self.review_agent._stage_rules(state["payload"])}

    def _rag_tool(self, state: _RiskFlow) -> _RiskFlow:
        payload = state["payload"]
        injected = self.retriever or getattr(self.review_agent, "rag_retriever", None)
        if not settings.rag_enabled and injected is None:
            return state
        try:
            tenant_id = payload.get("tenant_id", self.review_agent.tenant_id)
            if settings.llm_policy_for_tenant(tenant_id) != "allow_raw":
                payload["trace"].append(TraceStep(
                    step="rag_retrieval", detail="租户策略禁止外部处理，跳过知识检索",
                    status="skipped",
                ))
                return {"payload": {**payload, "retrieved_documents": []}}
            retriever = injected or KnowledgeRetriever.from_settings()
            categories = {
                item["id"]: item["category"] for item in payload.get("clause_categories", [])
            }
            retrieved: list[ClauseRetrieval] = []
            for clause in payload.get("clauses", [])[:settings.rag_max_clauses]:
                hits = retriever.retrieve(
                    f"{clause.heading or ''}\n{clause.text}"[:2000],
                    tenant_id=tenant_id,
                    categories=[categories.get(clause.id, "通用")],
                    top_k=settings.rag_top_k,
                )
                retrieved.append({
                    "clause_id": clause.id,
                    "documents": [asdict(hit) for hit in hits],
                })
            payload["trace"].append(TraceStep(
                step="rag_retrieval",
                detail=f"检索 {len(retrieved)} 条条款，命中 {sum(len(item['documents']) for item in retrieved)} 段依据",
            ))
            if len(payload.get("clauses", [])) > settings.rag_max_clauses:
                payload["trace"].append(TraceStep(
                    step="rag_retrieval", detail="部分条款超出知识检索数量上限",
                    status="degraded", error_code="RAG_BUDGET_EXCEEDED",
                ))
            return {"payload": {**payload, "retrieved_documents": retrieved}}
        except Exception as exc:  # noqa: BLE001
            logger.warning("RAG unavailable: %s", type(exc).__name__)
            payload["trace"].append(TraceStep(
                step="rag_retrieval", detail="知识检索不可用，继续规则及原有 LLM 审查",
                status="degraded", error_code="RAG_UNAVAILABLE",
            ))
            return {"payload": {**payload, "retrieved_documents": []}}

    def _basis_tool(self, state: _RiskFlow) -> _RiskFlow:
        payload = state["payload"]
        by_clause = {
            item["clause_id"]: item["documents"]
            for item in payload.get("retrieved_documents", [])
        }
        tenant_id = payload.get("tenant_id", self.review_agent.tenant_id)
        linked = 0
        for finding in payload.get("rule_findings", []):
            rule_id = finding.evidence.rule_id
            if not rule_id or not finding.clause_id:
                continue
            for document in by_clause.get(finding.clause_id, []):
                if document.get("tenant_id") not in {tenant_id, "global"}:
                    continue
                if rule_id not in document.get("rule_ids", []):
                    continue
                basis = LegalBasis(
                    source=document["source"], section=document["section"],
                    excerpt=document["text"][:500],
                )
                if basis not in finding.legal_basis:
                    finding.legal_basis.append(basis)
                    linked += 1
        if linked:
            payload["trace"].append(TraceStep(
                step="rag_basis", detail=f"按规则 ID 核验并附加 {linked} 条知识依据",
            ))
        return {"payload": payload}

    def _llm_tool(self, state: _RiskFlow) -> _RiskFlow:
        return {"payload": self.review_agent._stage_llm(state["payload"])}

    def _judge_tool(self, state: _RiskFlow) -> _RiskFlow:
        payload = state["payload"]
        if not settings.rag_llm_enabled or not payload.get("retrieved_documents"):
            return state
        tenant_id = payload.get("tenant_id", self.review_agent.tenant_id)
        if settings.llm_policy_for_tenant(tenant_id) != "allow_raw":
            return state
        by_clause = {item["clause_id"]: item["documents"] for item in payload["retrieved_documents"]}
        findings = []
        totals = {"reviewed": 0, "invalid_citations": 0, "prompt_tokens": 0, "completion_tokens": 0, "failed": 0}
        budget = min(settings.rag_max_clauses, settings.llm_max_review_clauses)
        eligible = [clause for clause in payload.get("clauses", []) if by_clause.get(clause.id)]
        limited = len(eligible) > budget
        for clause in eligible[:budget]:
            if not by_clause.get(clause.id):
                continue
            try:
                items, stats = judge_clause(
                    clause, by_clause[clause.id], tenant_id=tenant_id,
                    perspective=payload["perspective"],
                    client=getattr(self.review_agent, "rag_judge_client", None),
                )
                findings.extend(items)
                for key, value in stats.items():
                    totals[key] += value
            except Exception as exc:  # noqa: BLE001
                logger.warning("RAG judgment unavailable: %s", type(exc).__name__)
                totals["failed"] += 1
        degraded = bool(totals["failed"] or totals["invalid_citations"] or limited)
        payload["trace"].append(TraceStep(
            step="rag_judgment", detail=f"依据审查 {totals['reviewed']} 条，引用校验后保留 {len(findings)} 项发现",
            status="degraded" if degraded else "success",
            error_code="RAG_JUDGMENT_FAILED" if totals["failed"] else (
                "RAG_CITATION_INVALID" if totals["invalid_citations"] else (
                    "RAG_JUDGMENT_BUDGET_EXCEEDED" if limited else None
                )
            ),
        ))
        meta = {**payload.get("llm_meta", {}), "rag": {
            **totals, "budget_limited": max(0, len(eligible) - budget), "prompt_version": "contract-risk-v1",
        }}
        return {"payload": {**payload, "llm_findings": [*payload.get("llm_findings", []), *findings], "llm_meta": meta}}

    def _merge_tool(self, state: _RiskFlow) -> _RiskFlow:
        return {"payload": self.review_agent._stage_merge(state["payload"])}

    def _summarize_tool(self, state: _RiskFlow) -> _RiskFlow:
        return {"payload": self.review_agent._stage_summarize(state["payload"])}
