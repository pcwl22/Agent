"""Persist evaluation data and runtime rule state.

Revision ID: 20260710_0002
Revises: 20260710_0001
"""
from alembic import op

revision = "20260710_0002"
down_revision = "20260710_0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS real_eval_samples (
            sample_id TEXT PRIMARY KEY,
            payload JSONB NOT NULL,
            created_at TIMESTAMPTZ NOT NULL,
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """
    )
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS rule_candidates (
            candidate_id TEXT PRIMARY KEY,
            status TEXT NOT NULL,
            payload JSONB NOT NULL,
            created_at TIMESTAMPTZ NOT NULL,
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """
    )
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS evaluation_runs (
            id BIGSERIAL PRIMARY KEY,
            payload JSONB NOT NULL,
            created_at TIMESTAMPTZ NOT NULL,
            archived_at TIMESTAMPTZ
        )
        """
    )
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS rule_runtime_state (
            scope TEXT PRIMARY KEY,
            revision BIGINT NOT NULL,
            payload JSONB NOT NULL,
            active_version_id TEXT,
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """
    )
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS rule_versions (
            version_id TEXT PRIMARY KEY,
            payload JSONB NOT NULL,
            created_at TIMESTAMPTZ NOT NULL,
            parent_version_id TEXT
        )
        """
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_real_eval_samples_created ON real_eval_samples (created_at DESC)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_rule_candidates_status_created ON rule_candidates (status, created_at DESC)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_evaluation_runs_active_created ON evaluation_runs (created_at DESC) WHERE archived_at IS NULL"
    )


def downgrade() -> None:
    op.drop_table("rule_versions")
    op.drop_table("rule_runtime_state")
    op.drop_table("evaluation_runs")
    op.drop_table("rule_candidates")
    op.drop_table("real_eval_samples")
