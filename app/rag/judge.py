"""Grounded risk judgment; citation identities and excerpts remain application-owned."""
from __future__ import annotations

import json
from typing import Any

from pydantic import BaseModel, Field

from app.config import settings
from app.llm.client import LLMClient
from app.llm_reviewer import _validated_quote
from app.models import Clause, Evidence, Finding, LegalBasis, LLMFinding, SourceType
from app.review_roles import get_review_role, role_prompt_text


class Citation(BaseModel):
    document_id: str
    excerpt: str = Field(min_length=1, max_length=500)


class GroundedFinding(LLMFinding):
    citations: list[Citation] = Field(min_length=1, max_length=10)


class GroundedReview(BaseModel):
    findings: list[GroundedFinding] = Field(default_factory=list, max_length=20)


def judge_clause(
    clause: Clause, documents: list[dict[str, Any]], *, tenant_id: str,
    perspective: Any, client: LLMClient | None = None,
) -> tuple[list[Finding], dict[str, int]]:
    """Only an explicitly enabled, allowed tenant can send context to a model."""
    stats = {"reviewed": 0, "invalid_citations": 0, "prompt_tokens": 0, "completion_tokens": 0}
    if not settings.rag_llm_enabled or settings.llm_policy_for_tenant(tenant_id) != "allow_raw":
        return [], stats
    if client is None and not settings.effective_llm_api_key:
        raise RuntimeError("RAG judgment requires a configured LLM")
    allowed = {
        str(item["id"]): {**item, "text": str(item["text"])[:1500]}
        for item in documents[:settings.rag_top_k]
        if item.get("tenant_id") in {tenant_id, "global"} and item.get("id") and item.get("text")
    }
    if not allowed:
        return [], stats
    text = clause.text[:4000]
    reply = (client or LLMClient(tenant_id=tenant_id)).invoke_structured(
        "contract_risk",
        {"perspective": role_prompt_text(get_review_role(perspective)),
         "context_json": json.dumps({
             "clause": {"id": clause.id, "text": text},
             "documents": [{"document_id": key, "source": item["source"],
                            "section": item["section"], "text": item["text"]}
                           for key, item in allowed.items()],
         }, ensure_ascii=False)},
        GroundedReview,
    )
    if not isinstance(reply.parsed, GroundedReview):
        raise ValueError("invalid grounded review output")
    stats.update(reviewed=1, prompt_tokens=reply.prompt_tokens, completion_tokens=reply.completion_tokens)
    findings: list[Finding] = []
    for item in reply.parsed.findings:
        quote, valid, _reason = _validated_quote(text, item.quote)
        basis = []
        for citation in item.citations:
            document = allowed.get(citation.document_id)
            if document is None or citation.excerpt not in document["text"]:
                continue
            reference = LegalBasis(source=document["source"], section=document["section"], excerpt=citation.excerpt)
            if reference not in basis:
                basis.append(reference)
        if not valid or not basis or len(basis) != len(item.citations):
            stats["invalid_citations"] += 1
            continue
        findings.append(Finding(
            id=f"rag-{clause.id}-{len(findings) + 1}", clause_id=clause.id,
            finding_type=item.finding_type, risk_level=item.risk_level,
            title=item.title, detail=item.detail, suggestion=item.suggestion,
            evidence=Evidence(source_type=SourceType.LLM, rule_id=None, quote=quote, reference="contract-risk-v1"),
            legal_basis=basis,
            metadata={"rag_grounded": True, "prompt_version": "contract-risk-v1", "evidence_quote_valid": True},
        ))
    return findings, stats
