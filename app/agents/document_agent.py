"""Document extraction agent."""
from __future__ import annotations

from app.agents.base import BaseAgent
from app.graph.state import ContractState


class DocumentAgent(BaseAgent):
    name = "document_agent"

    def run(self, state: ContractState) -> ContractState:
        prepared = self.review_agent._stage_prepare(state)
        return self.review_agent._stage_parse(prepared)
