"""Supervisor graph for document, clause, risk, and report agents."""
from __future__ import annotations

from typing import Any

from langgraph.graph import END, START, StateGraph

from app.graph.state import ContractState


def next_agent(state: ContractState) -> str:
    completed = set(state.get("completed_agents", []))
    if "document_agent" not in completed:
        return "document_agent"
    if state.get("terminal"):
        return "report_agent" if "report_agent" not in completed else END
    if "clause_agent" not in completed:
        return "clause_agent"
    if "risk_agent" not in completed:
        return "risk_agent"
    if "report_agent" not in completed:
        return "report_agent"
    return END


def build_workflow(agents: dict[str, Any], *, checkpointer: Any = None) -> Any:
    graph = StateGraph(ContractState)
    graph.add_node("supervisor", lambda _state: {})
    for name, agent in agents.items():
        graph.add_node(name, agent)
        graph.add_edge(name, "supervisor")
    graph.add_edge(START, "supervisor")
    graph.add_conditional_edges(
        "supervisor",
        next_agent,
        {name: name for name in (*agents, END)},
    )
    return graph.compile(checkpointer=checkpointer)
