"""Clause stage implementation."""

from __future__ import annotations

from app.graph.state import ContractState
from app.review.context import ReviewContext
from app import parser
from app.contract_taxonomy import infer_contract_type
from app.models import TraceStep


def split(context: ReviewContext, state: ContractState) -> ContractState:
    clauses = context._step(
        state["trace"],
        "split",
        lambda: parser.split_clauses(state["full_text"]),
        summary=lambda value: f"切分出 {len(value)} 个条款",
    )
    return {**state, "clauses": clauses}


def classify(context: ReviewContext, state: ContractState) -> ContractState:
    code, label = infer_contract_type(state["filename"], state["full_text"])
    state["trace"].append(
        TraceStep(step="contract_type", detail=f"识别合同类型: {label} ({code})")
    )
    return {**state, "contract_type_code": code, "contract_type_label": label}
