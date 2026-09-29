"""Clause segmentation and deterministic taxonomy agent."""
from __future__ import annotations

from app.agents.base import BaseAgent
from app.graph.state import ContractState


_CATEGORIES = {
    "主体": ("甲方", "乙方", "当事人", "主体"),
    "付款": ("付款", "支付", "价款", "费用"),
    "交付": ("交付", "验收", "交货"),
    "违约": ("违约", "赔偿", "解除"),
    "保密": ("保密", "秘密", "披露"),
    "知识产权": ("知识产权", "著作权", "专利"),
}


def classify_clauses(clauses: list) -> list[dict[str, str]]:
    return [
        {
            "id": clause.id,
            "name": clause.heading or clause.id,
            "category": next(
                (category for category, keywords in _CATEGORIES.items()
                 if any(keyword in clause.text for keyword in keywords)),
                "其他",
            ),
            "text": clause.text,
            "location": f"{clause.char_start}:{clause.char_end}",
        }
        for clause in clauses
    ]


class ClauseAgent(BaseAgent):
    name = "clause_agent"

    def run(self, state: ContractState) -> ContractState:
        split = self.review_agent._stage_split(state)
        classified = self.review_agent._stage_classify(split)
        return {**classified, "clause_categories": classify_clauses(classified["clauses"])}
