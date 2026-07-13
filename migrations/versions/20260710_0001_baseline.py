"""Baseline reports, review jobs, and audit logs.

Revision ID: 20260710_0001
Revises: None
"""
from alembic import op

revision = "20260710_0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    # IF NOT EXISTS keeps the baseline safe for installations created by the
    # pre-Alembic application bootstrap code.
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS reports (
            report_id TEXT PRIMARY KEY,
            contract_name TEXT NOT NULL,
            contract_type TEXT NOT NULL,
            created_at TIMESTAMPTZ NOT NULL,
            summary JSONB NOT NULL,
            payload JSONB NOT NULL,
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """
    )
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS review_jobs (
            job_id TEXT PRIMARY KEY,
            status TEXT NOT NULL,
            filename TEXT NOT NULL,
            payload_path TEXT,
            use_span_extraction BOOLEAN NOT NULL DEFAULT false,
            review_perspective TEXT NOT NULL DEFAULT 'neutral',
            report_id TEXT,
            error TEXT,
            attempts INTEGER NOT NULL DEFAULT 0,
            lease_owner TEXT,
            lease_expires_at TIMESTAMPTZ,
            heartbeat_at TIMESTAMPTZ,
            created_at TIMESTAMPTZ NOT NULL,
            updated_at TIMESTAMPTZ NOT NULL
        )
        """
    )
    for statement in (
        "ALTER TABLE review_jobs ADD COLUMN IF NOT EXISTS payload_path TEXT",
        "ALTER TABLE review_jobs ADD COLUMN IF NOT EXISTS use_span_extraction BOOLEAN NOT NULL DEFAULT false",
        "ALTER TABLE review_jobs ADD COLUMN IF NOT EXISTS review_perspective TEXT NOT NULL DEFAULT 'neutral'",
        "ALTER TABLE review_jobs ADD COLUMN IF NOT EXISTS attempts INTEGER NOT NULL DEFAULT 0",
        "ALTER TABLE review_jobs ADD COLUMN IF NOT EXISTS lease_owner TEXT",
        "ALTER TABLE review_jobs ADD COLUMN IF NOT EXISTS lease_expires_at TIMESTAMPTZ",
        "ALTER TABLE review_jobs ADD COLUMN IF NOT EXISTS heartbeat_at TIMESTAMPTZ",
    ):
        op.execute(statement)
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS audit_logs (
            id BIGSERIAL PRIMARY KEY,
            action TEXT NOT NULL,
            resource_type TEXT NOT NULL,
            resource_id TEXT NOT NULL,
            detail JSONB NOT NULL DEFAULT '{}'::jsonb,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_review_jobs_claim ON review_jobs (status, lease_expires_at, created_at)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_audit_logs_created_at ON audit_logs (created_at DESC)"
    )


def downgrade() -> None:
    # Baseline downgrade is intentionally non-destructive for adopted databases.
    pass
