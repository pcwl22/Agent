"""State shared by the supervisor and the four review agents."""
from __future__ import annotations

import operator
from typing import Annotated, Any, TypedDict


class ContractState(TypedDict, total=False):
    contract_id: str
    task_id: str
    tenant_id: str
    user_id: str
    file_path: str
    filename: str
    use_span_extraction: bool
    review_perspective: Any
    review_started: float
    report_id: str
    trace: Annotated[list[Any], operator.add]
    risks: Annotated[list[Any], operator.add]
    completed_agents: list[str]
    current_agent: str
    error: str
    terminal: bool
    rule_snapshot: Any
    artifact_identity: dict[str, Any]
    role: Any
    perspective: Any
    document_text: str
    full_text: str
    clauses: list[Any]
    clause_categories: list[dict[str, str]]
    retrieved_documents: list[Any]
    suggestions: list[Any]
    contract_type_code: str
    contract_type_label: str
    rule_findings: list[Any]
    llm_findings: list[Any]
    llm_meta: dict[str, Any]
    span_findings: list[Any]
    merged: list[Any]
    summary: Any
    report: Any
    report_markdown: str
