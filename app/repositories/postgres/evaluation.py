"""Evaluation run records."""

from __future__ import annotations

from typing import Any


class EvaluationMixin:
    """Evaluation run records."""

    def _record_evaluation_run(self, run: dict[str, Any]) -> None:
        self._evaluation_repository.record_evaluation_run(run)

    def _record_evaluation_run_with_audit(
        self,
        run: dict[str, Any],
        audit: dict[str, Any],
    ) -> None:
        self._evaluation_repository.record_evaluation_run_with_audit(run, audit)

    def _list_evaluation_runs(self, limit: int = 12) -> list[dict[str, Any]]:
        return self._evaluation_repository.list_evaluation_runs(limit)

    def _reset_evaluation_runs(self) -> None:
        self._evaluation_repository.reset_evaluation_runs()

    def _reset_evaluation_runs_with_audit(self, audit: dict[str, Any]) -> None:
        self._evaluation_repository.reset_evaluation_runs_with_audit(audit)
