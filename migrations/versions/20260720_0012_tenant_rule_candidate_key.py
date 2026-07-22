"""Make rule candidate identity tenant-local.

Revision ID: 20260720_0012
Revises: 20260717_0011
"""
from alembic import op


revision = "20260720_0012"
down_revision = "20260717_0011"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE rule_candidates DROP CONSTRAINT rule_candidates_pkey")
    op.execute(
        "ALTER TABLE rule_candidates ADD CONSTRAINT rule_candidates_pkey "
        "PRIMARY KEY (tenant_id, candidate_id)"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE rule_candidates DROP CONSTRAINT rule_candidates_pkey")
    op.execute(
        "ALTER TABLE rule_candidates ADD CONSTRAINT rule_candidates_pkey "
        "PRIMARY KEY (candidate_id)"
    )
