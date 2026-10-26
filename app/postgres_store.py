"""PostgreSQL-backed platform store.

The implementation is split across app/repositories/postgres/ by aggregate;
this module keeps the historical import path and public surface.
"""

from __future__ import annotations

from app.ports.errors import AuditWriteError
from app.ports.errors import RuleStateConflict as _RuleStateConflict
from app.repositories.postgres.audit import AuditMixin
from app.repositories.postgres.auth import AuthMixin
from app.repositories.postgres.base import PostgresStoreBase
from app.repositories.postgres.canary import CanaryMixin
from app.repositories.postgres.contracts import ContractMixin
from app.repositories.postgres.evaluation import EvaluationMixin
from app.repositories.postgres.iterations import IterationMixin
from app.repositories.postgres.jobs import JobMixin
from app.repositories.postgres.reports import ReportMixin
from app.repositories.postgres.rules import RuleMixin
from app.repositories.postgres.samples import SampleMixin

__all__ = ["AuditWriteError", "PostgresStore", "_RuleStateConflict"]


class PostgresStore(
    PostgresStoreBase,
    ContractMixin,
    AuthMixin,
    ReportMixin,
    JobMixin,
    SampleMixin,
    RuleMixin,
    EvaluationMixin,
    IterationMixin,
    CanaryMixin,
    AuditMixin,
):
    """Persistent store for reports, async jobs, and audit logs."""
