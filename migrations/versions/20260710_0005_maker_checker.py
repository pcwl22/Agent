"""Add maker-checker identities and artifact-bound approvals.

Revision ID: 20260710_0005
Revises: 20260710_0004
"""
from alembic import op

revision = "20260710_0005"
down_revision = "20260710_0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE rule_candidates ADD COLUMN created_by TEXT")
    op.execute("ALTER TABLE iteration_runs ADD COLUMN proposer_actor TEXT")
    op.execute(
        """
        CREATE TABLE iteration_approvals (
            iteration_id TEXT NOT NULL REFERENCES iteration_runs(iteration_id),
            actor_id TEXT NOT NULL,
            artifact_sha256 TEXT NOT NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            PRIMARY KEY (iteration_id, actor_id, artifact_sha256)
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_iteration_approvals_iteration_created "
        "ON iteration_approvals (iteration_id, created_at)"
    )


def downgrade() -> None:
    op.drop_table("iteration_approvals")
    op.drop_column("iteration_runs", "proposer_actor")
    op.drop_column("rule_candidates", "created_by")
