"""Clause segmentation and tenant-governed taxonomy agent."""
from __future__ import annotations

import json
from typing import Literal

from pydantic import BaseModel

from app.agents.base import BaseAgent
from app.config import settings
from app.graph.state import ContractState
from app.llm.client import LLMClient
from app.logger import get_logger
from app.models import Clause, TraceStep


logger = get_logger(__name__)


_CATEGORIES = {
    "付款": ("付款", "支付", "价款", "费用"),
    "交付": ("交付", "验收", "交货"),
    "违约": ("违约", "赔偿", "解除"),
    "保密": ("保密", "秘密", "披露"),
    "知识产权": ("知识产权", "著作权", "专利"),
    "主体": ("甲方", "乙方", "当事人", "主体"),
}


Category = Literal["主体", "付款", "交付", "违约", "保密", "知识产权", "其他"]
_MAX_BATCH_CLAUSES = 8
_MAX_BATCH_CHARS = 8000
_MAX_CLAUSE_CHARS = 4000


class ClassifiedClause(BaseModel):
    id: str
    category: Category


class ClauseClassification(BaseModel):
    clauses: list[ClassifiedClause]


def classify_clauses(clauses: list[Clause]) -> list[dict[str, str]]:
    return [
        {
            "id": clause.id,
            "name": clause.heading or clause.id,
            "category": next(
                (category for text in (clause.heading or "", clause.text)
                 for category, keywords in _CATEGORIES.items()
                 if any(keyword in text for keyword in keywords)),
                "其他",
            ),
            "text": clause.text,
            "location": f"{clause.char_start}:{clause.char_end}",
        }
        for clause in clauses
    ]


def _batches(clauses: list[Clause]) -> list[list[Clause]]:
    batches: list[list[Clause]] = []
    batch: list[Clause] = []
    chars = 0
    for clause in clauses:
        size = min(len(clause.text), _MAX_CLAUSE_CHARS)
        if batch and (len(batch) >= _MAX_BATCH_CLAUSES or chars + size > _MAX_BATCH_CHARS):
            batches.append(batch)
            batch, chars = [], 0
        batch.append(clause)
        chars += size
    if batch:
        batches.append(batch)
    return batches


def classify_clauses_with_llm(
    clauses: list[Clause], *, tenant_id: str, client: LLMClient | None = None,
) -> tuple[list[dict[str, str]], int, int]:
    """Overlay validated model categories on keyword results; return classified/failed batch counts."""
    result = classify_clauses(clauses)
    if not clauses or not settings.effective_llm_api_key:
        return result, 0, 0
    if settings.llm_policy_for_tenant(tenant_id) != "allow_raw":
        return result, 0, 0
    selected = clauses[:settings.llm_max_review_clauses]
    if not selected:
        return result, 0, 0
    client = client or LLMClient(tenant_id=tenant_id)
    by_id = {item["id"]: item for item in result}
    classified = 0
    failed_batches = 0
    for batch in _batches(selected):
        payload = json.dumps(
            [{"id": clause.id, "heading": (clause.heading or "")[:256],
              "text": clause.text[:_MAX_CLAUSE_CHARS]}
             for clause in batch],
            ensure_ascii=False,
        )
        try:
            reply = client.invoke_structured(
                "clause_classify", {"clauses_json": payload}, ClauseClassification
            )
            if not isinstance(reply.parsed, ClauseClassification):
                failed_batches += 1
                continue
            expected = {clause.id for clause in batch}
            seen: set[str] = set()
            for item in reply.parsed.clauses:
                if item.id not in expected or item.id in seen:
                    continue
                seen.add(item.id)
                by_id[item.id]["category"] = item.category
                classified += 1
            if len(seen) != len(expected):
                failed_batches += 1
        except Exception as exc:  # noqa: BLE001
            logger.warning("Clause classification unavailable for tenant %s: %s", tenant_id, type(exc).__name__)
            failed_batches += 1
    return result, classified, failed_batches


class ClauseAgent(BaseAgent):
    name = "clause_agent"

    def run(self, state: ContractState) -> ContractState:
        split = self.review_agent._stage_split(state)
        classified = self.review_agent._stage_classify(split)
        if settings.clause_llm_classify_enabled:
            categories, model_count, failed_batches = classify_clauses_with_llm(
                classified["clauses"], tenant_id=state.get("tenant_id", self.review_agent.tenant_id)
            )
            if model_count or failed_batches:
                classified["trace"].append(TraceStep(
                    step="clause_classification",
                    detail=f"模型分类 {model_count} 条；失败批次 {failed_batches}，其余使用关键词分类",
                    status="degraded" if failed_batches else "success",
                    error_code="LLM_CLASSIFICATION_FAILED" if failed_batches else None,
                ))
        else:
            categories = classify_clauses(classified["clauses"])
        return {**classified, "clause_categories": categories}
