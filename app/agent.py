"""
合同审查工作流入口与装配器。

阶段实现位于 app.review，通过显式 ReviewContext 协议使用运行能力。
本模块组装四个 Agent，提供同步审查、任务恢复及兼容调用入口：

    解析 → 条款切分 → 规则引擎(确定性护栏)
         → LLM 审查(语义判断) → 去重合并 → 风险汇总 → 报告

设计要点:
  - 每一步都写入 trace,保证全链路可观测、可复现(产品化的可信基础)
  - 规则引擎与 LLM 的发现分别标注来源(rule / llm),互为补充
  - 对同一条款、同类问题做去重,避免规则与 LLM 重复报同一风险
  - 任何单步失败都被捕获并记入 trace,不让整条流水线崩溃(优雅降级)
  - 每个租户 Agent 独占可变规则引擎,避免 runtime 快照跨租户污染
"""

from __future__ import annotations

import uuid
from pathlib import Path

from app import parser  # noqa: F401 - existing monkeypatch seam
from app.llm_reviewer import LLMReviewer
from app.models import (
    ReviewReport,
    ReviewPerspective,
)
from app.rule_engine import RuleEngine
from app.graph.state import ContractState
from app.graph.workflow import build_workflow
from app.graph.checkpoint import review_checkpointer
from app.agents.document_agent import DocumentAgent
from app.agents.clause_agent import ClauseAgent
from app.agents.risk_agent import RiskAgent
from app.agents.report_agent import ReportAgent
from app.upload_utils import delete_job_payload, save_job_payload

from app.review import document as document_stage, clause as clause_stage
from app.review import risk as risk_stage, report as report_stage
from app.review import findings as finding_stage, execution as execution_stage
from app.review.findings import _attach_rewrite_suggestion as _attach_rewrite_suggestion

_RULES_PATH = Path(__file__).resolve().parent.parent / "rules" / "general_commercial"


class ContractReviewAgent:
    """合同审查 Agent。一次实例化,可复用于多次审查。

    Agent 由依赖层按租户缓存,因此每个租户只需加载一次规则。规则引擎包含
    可变 runtime 快照和 revision,不能跨租户或跨 Agent 实例共享。
    """

    def __init__(
        self,
        rules_path: str | Path = _RULES_PATH,
        *,
        tenant_id: str = "default",
    ):
        self.tenant_id = tenant_id
        self.rule_engine = RuleEngine(rules_path)
        self.llm_reviewer = LLMReviewer(tenant_id=tenant_id)
        self.rag_retriever = None
        self.review_graph = self._build_workflow()

    def _build_workflow(self, *, store=None, checkpointer=None):
        return build_workflow(
            {
                "document_agent": DocumentAgent(self, store=store),
                "clause_agent": ClauseAgent(self, store=store),
                "risk_agent": RiskAgent(self, store=store),
                "report_agent": ReportAgent(self, store=store),
            },
            checkpointer=checkpointer,
        )

    # ------------------------------------------------------------------ #
    # 对外主入口
    # ------------------------------------------------------------------ #
    def review(
        self,
        data: bytes,
        filename: str,
        *,
        use_span_extraction: bool = False,
        review_perspective: ReviewPerspective | str = ReviewPerspective.NEUTRAL,
    ) -> ReviewReport:
        """Run the LangGraph review workflow and return its report."""
        task_id = f"sync-{uuid.uuid4().hex}"
        path = save_job_payload(task_id, filename, data, tenant_id=self.tenant_id)
        try:
            state: ContractState = {
                "task_id": task_id,
                "tenant_id": self.tenant_id,
                "file_path": str(path),
                "filename": filename,
                "use_span_extraction": use_span_extraction,
                "review_perspective": review_perspective,
            }
            return self.review_graph.invoke(state)["report"]
        finally:
            delete_job_payload(path)

    def review_task(
        self,
        task_id: str,
        file_path: str,
        filename: str,
        *,
        use_span_extraction: bool = False,
        review_perspective: ReviewPerspective | str = ReviewPerspective.NEUTRAL,
        contract_id: str = "",
        user_id: str = "",
        store=None,
    ) -> ReviewReport:
        """Resume a queued task from its last completed checkpoint when available."""
        with review_checkpointer(self.tenant_id) as saver:
            graph = self._build_workflow(store=store, checkpointer=saver)
            config = {"configurable": {"thread_id": f"{self.tenant_id}:{task_id}"}}
            snapshot = graph.get_state(config)
            if snapshot.values.get("report") is not None:
                return snapshot.values["report"]
            initial: ContractState | None = None
            if not snapshot.values:
                initial = {
                    "task_id": task_id,
                    "contract_id": contract_id,
                    "tenant_id": self.tenant_id,
                    "user_id": user_id,
                    "file_path": file_path,
                    "filename": filename,
                    "use_span_extraction": use_span_extraction,
                    "review_perspective": review_perspective,
                }
            return graph.invoke(initial, config)["report"]

    def _stage_prepare(self, state: ContractState) -> ContractState:
        return document_stage.prepare(self, state)

    def _stage_parse(self, state: ContractState) -> ContractState:
        return document_stage.parse(self, state)

    def _stage_split(self, state: ContractState) -> ContractState:
        return clause_stage.split(self, state)

    def _stage_classify(self, state: ContractState) -> ContractState:
        return clause_stage.classify(self, state)

    def _stage_rules(self, state: ContractState) -> ContractState:
        return risk_stage.rules(self, state)

    def _stage_llm(self, state: ContractState) -> ContractState:
        return risk_stage.llm(self, state)

    def _stage_merge(self, state: ContractState) -> ContractState:
        return risk_stage.merge(self, state)

    def _stage_summarize(self, state: ContractState) -> ContractState:
        return risk_stage.summarize(self, state)

    def _stage_report(self, state: ContractState) -> ContractState:
        return report_stage.report(self, state)

    def _observe_review(self, report: ReviewReport, started_at: float) -> None:
        report_stage.observe_review(self, report, started_at)

    _merge_findings = staticmethod(finding_stage._merge_findings)
    _fallback_merge_findings = staticmethod(finding_stage._fallback_merge_findings)
    _step = staticmethod(execution_stage.step)
