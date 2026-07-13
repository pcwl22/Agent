"""Add autonomous iteration control-plane state and events.

Revision ID: 20260710_0004
Revises: 20260710_0003
"""
from alembic import op

revision = "20260710_0004"
down_revision = "20260710_0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE iteration_runs (
            iteration_id TEXT PRIMARY KEY,
            candidate_id TEXT NOT NULL,
            mode TEXT NOT NULL,
            status TEXT NOT NULL,
            baseline_revision BIGINT NOT NULL,
            target_version_id TEXT,
            payload JSONB NOT NULL,
            created_at TIMESTAMPTZ NOT NULL,
            updated_at TIMESTAMPTZ NOT NULL
        )
        """
    )
    op.execute(
        """
        CREATE TABLE iteration_events (
            id BIGSERIAL PRIMARY KEY,
            iteration_id TEXT NOT NULL REFERENCES iteration_runs(iteration_id),
            event_type TEXT NOT NULL,
            detail JSONB NOT NULL DEFAULT '{}'::jsonb,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_iteration_runs_status_created ON iteration_runs (status, created_at DESC)"
    )
    op.execute(
        "CREATE INDEX ix_iteration_events_iteration_id ON iteration_events (iteration_id, id)"
    )


def downgrade() -> None:
    op.drop_table("iteration_events")
    op.drop_table("iteration_runs")
