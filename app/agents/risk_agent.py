"""Compatibility wrapper around the existing rules and LLM risk stages."""
from __future__ import annotations

from app.agents.base import BaseAgent
from app.graph.state import ContractState


class RiskAgent(BaseAgent):
    name = "risk_agent"

    def run(self, state: ContractState) -> ContractState:
        after_rules = self.review_agent._stage_rules(state)
        after_llm = self.review_agent._stage_llm(after_rules)
        after_merge = self.review_agent._stage_merge(after_llm)
        summarized = self.review_agent._stage_summarize(after_merge)
        return {**summarized, "risks": summarized["merged"]}
