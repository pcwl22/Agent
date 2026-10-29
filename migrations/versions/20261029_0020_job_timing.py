"""Persist per-cycle job timing without inventing historical timestamps."""

from alembic import op
import sqlalchemy as sa

revision = "20261029_0020"
down_revision = "20261001_0019"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for name in ("enqueued_at", "first_started_at", "completed_at"):
        op.add_column(
            "review_jobs", sa.Column(name, sa.DateTime(timezone=True), nullable=True)
        )
    op.add_column(
        "review_jobs", sa.Column("cycle_attempts", sa.Integer(), nullable=True)
    )


def downgrade() -> None:
    for name in ("cycle_attempts", "completed_at", "first_started_at", "enqueued_at"):
        op.drop_column("review_jobs", name)
