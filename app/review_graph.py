"""LangGraph workflow for one contract review.

The graph owns orchestration only. Parsing, rule evaluation, LLM review and
report construction remain regular application code so their contracts stay
deterministic and testable.
"""
from __future__ import annotations

from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph


class ReviewState(TypedDict, total=False):
    data: bytes
    filename: str
    use_span_extraction: bool
    review_perspective: Any
    review_started: float
    report_id: str
    trace: list[Any]
    rule_snapshot: Any
    artifact_identity: dict[str, Any]
    role: Any
    perspective: Any
    full_text: str
    clauses: list[Any]
    contract_type_code: str
    contract_type_label: str
    rule_findings: list[Any]
    llm_findings: list[Any]
    llm_meta: dict[str, Any]
    span_findings: list[Any]
    merged: list[Any]
    summary: Any
    report: Any
    terminal: bool


def build_review_graph(agent: Any):
    """Build a per-tenant graph bound to one isolated review agent."""
    graph = StateGraph(ReviewState)
    graph.add_node("prepare", agent._graph_prepare)
    graph.add_node("parse", agent._graph_parse)
    graph.add_node("split", agent._graph_split)
    graph.add_node("classify", agent._graph_classify)
    graph.add_node("rules", agent._graph_rules)
    graph.add_node("llm", agent._graph_llm)
    graph.add_node("merge", agent._graph_merge)
    graph.add_node("summarize", agent._graph_summarize)
    graph.add_node("report", agent._graph_report)

    graph.add_edge(START, "prepare")
    graph.add_edge("prepare", "parse")
    graph.add_conditional_edges(
        "parse",
        lambda state: "report" if state.get("terminal") else "split",
        {"report": "report", "split": "split"},
    )
    graph.add_edge("split", "classify")
    graph.add_edge("classify", "rules")
    graph.add_edge("rules", "llm")
    graph.add_edge("llm", "merge")
    graph.add_edge("merge", "summarize")
    graph.add_edge("summarize", "report")
    graph.add_edge("report", END)
    return graph.compile()
