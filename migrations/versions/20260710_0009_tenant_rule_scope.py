"""Make runtime rule scopes tenant-local.

Revision ID: 20260710_0009
Revises: 20260710_0008
"""
from alembic import op

revision = "20260710_0009"
down_revision = "20260710_0008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Revision 0006 added tenant ownership but retained the legacy scope-only
    # primary key.  Under RLS that made another tenant's invisible `default`
    # row block initialization with a uniqueness conflict.
    op.execute(
        "ALTER TABLE rule_runtime_state "
        "DROP CONSTRAINT rule_runtime_state_pkey"
    )
    op.execute(
        "ALTER TABLE rule_runtime_state "
        "ADD CONSTRAINT rule_runtime_state_pkey PRIMARY KEY (tenant_id, scope)"
    )


def downgrade() -> None:
    op.execute(
        """
        DO $migration$
        BEGIN
            IF EXISTS (
                SELECT scope
                FROM rule_runtime_state
                GROUP BY scope
                HAVING count(*) > 1
            ) THEN
                RAISE EXCEPTION
                    'cannot restore global rule scope uniqueness while tenant-local duplicates exist';
            END IF;
        END
        $migration$
        """
    )
    op.execute(
        "ALTER TABLE rule_runtime_state "
        "DROP CONSTRAINT rule_runtime_state_pkey"
    )
    op.execute(
        "ALTER TABLE rule_runtime_state "
        "ADD CONSTRAINT rule_runtime_state_pkey PRIMARY KEY (scope)"
    )
