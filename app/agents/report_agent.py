"""Compatibility wrapper around report assembly."""
from __future__ import annotations

from app.agents.base import BaseAgent
from app.graph.state import ContractState


class ReportAgent(BaseAgent):
    name = "report_agent"

    def run(self, state: ContractState) -> ContractState:
        return self.review_agent._stage_report(state)
