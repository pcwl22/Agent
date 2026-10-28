"""Shared execution accounting for graph agents."""
from __future__ import annotations

import time
import uuid
from typing import Any, Literal, cast

from app.cache.redis_client import set_agent_run_status
from app.contract_records import AgentExecutionRecord
from app.graph.state import ContractState
from app.logger import get_logger


logger = get_logger(__name__)


class BaseAgent:
    name = "base_agent"

    def __init__(self, review_agent: Any, *, store: Any = None) -> None:
        self.review_agent = review_agent
        self.store = store

    def __call__(self, state: ContractState) -> ContractState:
        task_id = state.get("task_id", "")
        tenant_id = state.get("tenant_id", self.review_agent.tenant_id)
        self._status(tenant_id, task_id, "running")
        started = time.perf_counter()
        working: dict[str, Any] = {**state, "trace": list(state.get("trace", []))}
        status: Literal["waiting", "running", "completed", "failed"] = "completed"
        error = ""
        try:
            working = dict(self.run(cast(ContractState, working)))
            original: dict[str, Any] = dict(state)
            delta: dict[str, Any] = {
                key: value
                for key, value in working.items()
                if key != "trace" and (key not in original or value is not original[key])
            }
            delta["trace"] = working["trace"][len(state.get("trace", [])):]
            delta["completed_agents"] = [*state.get("completed_agents", []), self.name]
            delta["current_agent"] = self.name
            return cast(ContractState, delta)
        except Exception as exc:
            status = "failed"
            error = "AGENT_TIMEOUT" if isinstance(exc, TimeoutError) else "AGENT_EXECUTION_FAILED"
            logger.exception("Agent %s failed for task %s", self.name, task_id)
            raise
        finally:
            duration_ms = round((time.perf_counter() - started) * 1000, 1)
            self._status(tenant_id, task_id, status, duration_ms)
            contract_id = state.get("contract_id", "")
            if self.store is not None and task_id and contract_id:
                try:
                    self.store.views.contracts.save_agent_execution(AgentExecutionRecord(
                        execution_id=str(uuid.uuid4()),
                        tenant_id=tenant_id,
                        contract_id=contract_id,
                        task_id=task_id,
                        agent_name=self.name,
                        input_summary=f"clauses={len(state.get('clauses', []))}",
                        output_summary=f"trace_steps={len(working.get('trace', []))}",
                        status=status,
                        duration_ms=duration_ms,
                        error=error,
                    ))
                except Exception:  # noqa: BLE001
                    logger.exception("Failed to persist agent execution: %s", self.name)

    def _status(
        self, tenant_id: str, task_id: str, status: str, duration_ms: float | None = None
    ) -> None:
        if not task_id:
            return
        try:
            set_agent_run_status(
                tenant_id, task_id, agent_name=self.name,
                status=status, duration_ms=duration_ms,
            )
        except Exception:  # noqa: BLE001
            logger.warning("Agent status cache unavailable: %s", self.name)

    def run(self, state: ContractState) -> ContractState:
        raise NotImplementedError
