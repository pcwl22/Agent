"""Aggregate-scoped views over a persistence adapter.

`PostgresStore` composes eleven per-aggregate modules, but callers still receive
one object with the whole method surface. Services therefore depend on everything
at once: a report use case can call `store.claim_jobs()` and nothing complains.

A view exposes only the methods that belong to one aggregate. Anything else
raises ``AttributeError``, so accidental cross-aggregate coupling fails in tests
instead of spreading silently. Views delegate to the same adapter instance, so
tenant binding, connection pooling and transactions are unchanged.

The registry below is the single source of truth for "which method belongs to
which aggregate"; ``tests/test_store_views.py`` checks it against the modules in
``app/repositories/postgres`` and against ``PostgresStore``.
"""
from __future__ import annotations

from typing import Any, Protocol, cast

from app.ports.view_protocols import (
    AuditStoreView,
    AuthStoreView,
    CanaryStoreView,
    ContractStoreView,
    EvaluationStoreView,
    IterationStoreView,
    JobStoreView,
    RealSampleStoreView,
    ReportStoreView,
    RuleStoreView,
)

#: aggregate name -> public method names it owns.
AGGREGATE_METHODS: dict[str, frozenset[str]] = {
    "contracts": frozenset(
        {
            "create_contract",
            "get_contract",
            "get_contract_for_task",
            "get_latest_contract_task",
            "link_contract_task",
            "list_agent_executions",
            "list_contracts",
            "save_agent_execution",
        }
    ),
    "auth": frozenset(
        {
            "create_auth_session",
            "is_auth_session_active",
            "login_rate_limit_record_failure",
            "login_rate_limit_record_success",
            "login_rate_limit_retry_after",
            "revoke_auth_session",
        }
    ),
    "reports": frozenset(
        {
            "complete_job_with_report",
            "complete_job_with_report_and_audit",
            "delete_jobs_for_report",
            "delete_report",
            "delete_report_with_jobs",
            "delete_report_with_jobs_and_payloads",
            "get_report",
            "list_report_summaries",
            "list_reports",
            "save_report",
            "save_report_if_revision",
            "save_report_if_revision_with_audit",
            "save_report_with_audit",
        }
    ),
    "jobs": frozenset(
        {
            "claim_job",
            "claim_jobs",
            "complete_job_payload_cleanup",
            "complete_job_payload_cleanup_by_path",
            "count_jobs_by_status",
            "get_job_queue_snapshot",
            "create_job_idempotently",
            "create_job_idempotently_with_audit",
            "create_job_with_audit",
            "admit_job_with_audit",
            "requeue_job_with_admission",
            "delete_dead_letter_job",
            "delete_dead_letter_job_with_audit",
            "fail_job_payload_cleanup",
            "get_job",
            "heartbeat_job",
            "list_job_payload_cleanups",
            "list_jobs",
            "list_terminal_job_payloads",
            "mark_terminal_job_payload_cleaned",
            "purge_expired_dead_letter_jobs",
            "purge_expired_dead_letter_jobs_with_audit",
            "requeue_job",
            "requeue_job_with_audit",
            "save_job",
            "sweep_exhausted_jobs",
            "update_job_if_owner",
            "update_job_if_owner_with_audit",
        }
    ),
    "samples": frozenset(
        {
            "create_real_sample",
            "create_real_sample_with_audit",
            "delete_real_sample",
            "delete_real_sample_with_audit",
            "list_real_samples",
            "list_real_samples_page",
            "update_real_sample",
            "update_real_sample_if_label_fingerprint",
            "update_real_sample_with_audit",
        }
    ),
    "rules": frozenset(
        {
            "accept_rule_candidate_and_activate",
            "create_rule_candidate",
            "create_rule_candidate_with_audit",
            "delete_rule_candidate",
            "delete_rule_version_record",
            "delete_rule_version_record_with_audit",
            "get_rule_runtime_revision",
            "get_rule_runtime_state",
            "get_rule_version_record",
            "list_rule_candidates",
            "list_rule_candidates_page",
            "list_rule_version_records",
            "list_rule_version_records_page",
            "rollback_rule_runtime_with_audit",
            "save_rule_runtime_state",
            "save_rule_runtime_state_with_audit",
            "save_rule_version_and_activate",
            "save_rule_version_and_activate_with_audit",
            "save_rule_version_record",
            "transition_rule_candidate",
            "transition_rule_candidate_with_audit",
        }
    ),
    "evaluation": frozenset(
        {
            "list_evaluation_runs",
            "record_evaluation_run",
            "record_evaluation_run_with_audit",
            "reset_evaluation_runs",
            "reset_evaluation_runs_with_audit",
        }
    ),
    "iterations": frozenset(
        {
            "add_iteration_event",
            "create_iteration_run",
            "create_iteration_run_with_event_and_audit",
            "delete_iteration_run",
            "get_iteration_run",
            "list_iteration_approvals",
            "list_iteration_events",
            "list_iteration_runs",
            "update_iteration_run_if_status",
        }
    ),
    "canary": frozenset(
        {
            "create_canary_deployment",
            "create_canary_deployment_with_event_and_audit",
            "get_canary_deployment",
            "get_iteration_canary_gate",
            "list_active_canary_deployments",
            "list_canary_deployments",
            "list_shadow_observations",
            "promote_iteration_and_candidate",
            "record_shadow_observation",
            "rollback_iteration_run",
        }
    ),
    "audit": frozenset(
        {
            "add_audit",
            "append_audit",
            "list_audit_logs",
            "verify_audit_chain",
        }
    ),
}

#: Aggregates that are attached to every adapter instance as attributes.
ATTACHED = tuple(AGGREGATE_METHODS)


class AggregateView:
    """Read-only facade exposing one aggregate's methods on a store adapter."""

    def __init__(self, owner: Any, aggregate: str) -> None:
        object.__setattr__(self, "_owner", owner)
        object.__setattr__(self, "_aggregate", aggregate)
        object.__setattr__(self, "_allowed", AGGREGATE_METHODS[aggregate])

    @property
    def aggregate(self) -> str:
        return self._aggregate

    def __getattr__(self, name: str) -> Any:
        if name.startswith("_"):
            raise AttributeError(name)
        if name not in self._allowed:
            raise AttributeError(
                f"{self._aggregate} view does not expose {name!r}; "
                f"use the aggregate that owns it (allowed: {', '.join(sorted(self._allowed))})"
            )
        # An override declared on the concrete class wins, so test doubles that
        # subclass a real adapter keep intercepting calls. Production adapters
        # declare aggregate methods privately (``_save_report``).
        owner_cls = type(self._owner)
        override = owner_cls.__dict__.get(name)
        if override is not None:
            return override.__get__(self._owner, owner_cls)
        implementation = getattr(self._owner, "_" + name, None)
        if implementation is None:
            implementation = getattr(self._owner, name, None)
        if implementation is None:
            raise AttributeError(
                f"{type(self._owner).__name__} does not implement {name!r} "
                f"for the {self._aggregate} aggregate"
            )
        return implementation

    def __dir__(self) -> list[str]:
        return sorted(self._allowed)

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"<AggregateView {self._aggregate} of {type(self._owner).__name__}>"


class StoreViews:
    """Namespace holding one :class:`AggregateView` per aggregate.

    Kept under a single attribute (``store.views``) so attaching views can never
    collide with adapter state such as a ``reports`` dictionary. The annotations
    are the generated Protocols, so callers get static checks on
    ``store.views.<aggregate>.<method>``.
    """

    contracts: ContractStoreView
    auth: AuthStoreView
    reports: ReportStoreView
    jobs: JobStoreView
    samples: RealSampleStoreView
    rules: RuleStoreView
    evaluation: EvaluationStoreView
    iterations: IterationStoreView
    canary: CanaryStoreView
    audit: AuditStoreView

    def __init__(self, owner: Any) -> None:
        object.__setattr__(self, "_owner", owner)
        for aggregate in AGGREGATE_METHODS:
            object.__setattr__(
                self,
                aggregate,
                cast(Any, AggregateView(owner, aggregate)),
            )

    def __getattr__(self, name: str) -> AggregateView:
        if name.startswith("_"):
            raise AttributeError(name)
        raise AttributeError(
            f"unknown store aggregate {name!r}; expected one of {', '.join(sorted(AGGREGATE_METHODS))}"
        )

    def __dir__(self) -> list[str]:
        return sorted(AGGREGATE_METHODS)

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"<StoreViews of {type(self._owner).__name__}>"


def attach_aggregate_views(store: Any) -> Any:
    """Attach the ``views`` namespace to ``store`` and return it."""
    setattr(store, "views", StoreViews(store))
    return store


def view_for(store: Any, method: str) -> "AggregateView | None":
    """Return the aggregate view that owns ``method``, or ``None`` if unknown."""
    views = getattr(store, "views", None)
    if views is None:
        return None
    for aggregate, methods in AGGREGATE_METHODS.items():
        if method in methods:
            return getattr(views, aggregate)
    return None

class StoreWithViews(Protocol):
    """Anything exposing the aggregate views (adapters and test doubles)."""

    views: StoreViews
