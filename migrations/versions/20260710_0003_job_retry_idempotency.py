"""Add job retry, dead-letter, and idempotency metadata.

Revision ID: 20260710_0003
Revises: 20260710_0002
"""
from alembic import op

revision = "20260710_0003"
down_revision = "20260710_0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    statements = (
        "ALTER TABLE review_jobs ADD COLUMN IF NOT EXISTS max_attempts INTEGER NOT NULL DEFAULT 3",
        "ALTER TABLE review_jobs ADD COLUMN IF NOT EXISTS next_run_at TIMESTAMPTZ",
        "ALTER TABLE review_jobs ADD COLUMN IF NOT EXISTS last_error_code TEXT",
        "ALTER TABLE review_jobs ADD COLUMN IF NOT EXISTS last_error_at TIMESTAMPTZ",
        "ALTER TABLE review_jobs ADD COLUMN IF NOT EXISTS dead_lettered_at TIMESTAMPTZ",
        "ALTER TABLE review_jobs ADD COLUMN IF NOT EXISTS idempotency_scope TEXT",
        "ALTER TABLE review_jobs ADD COLUMN IF NOT EXISTS idempotency_key_hash TEXT",
        "ALTER TABLE review_jobs ADD COLUMN IF NOT EXISTS request_fingerprint TEXT",
    )
    for statement in statements:
        op.execute(statement)
    op.execute(
        "UPDATE review_jobs SET next_run_at = created_at WHERE status = 'queued' AND next_run_at IS NULL"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_review_jobs_due ON review_jobs (next_run_at, created_at) WHERE status = 'queued'"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_review_jobs_expired ON review_jobs (lease_expires_at) WHERE status = 'running'"
    )
    op.execute(
        """
        CREATE UNIQUE INDEX IF NOT EXISTS ux_review_jobs_idempotency
        ON review_jobs (idempotency_scope, idempotency_key_hash)
        WHERE idempotency_key_hash IS NOT NULL
        """
    )


def downgrade() -> None:
    op.drop_index("ux_review_jobs_idempotency", table_name="review_jobs")
    op.drop_index("ix_review_jobs_expired", table_name="review_jobs")
    op.drop_index("ix_review_jobs_due", table_name="review_jobs")
    for column in (
        "request_fingerprint",
        "idempotency_key_hash",
        "idempotency_scope",
        "dead_lettered_at",
        "last_error_at",
        "last_error_code",
        "next_run_at",
        "max_attempts",
    ):
        op.drop_column("review_jobs", column)
