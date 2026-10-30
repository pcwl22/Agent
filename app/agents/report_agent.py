"""Compatibility wrapper around report assembly."""
from __future__ import annotations

from app.agents.base import BaseAgent
from app.graph.state import ContractState
from app.tools.export_tools import render_report_markdown


class ReportAgent(BaseAgent):
    name = "report_agent"

    def run(self, state: ContractState) -> ContractState:
        result = self.review_agent._stage_report(state)
        result["report_markdown"] = render_report_markdown(result["report"])
        return result
