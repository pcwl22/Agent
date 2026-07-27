"""Add a pre-authentication shared login failure budget.

Revision ID: 20260722_0013
Revises: 20260720_0012
"""
from alembic import op


revision = "20260722_0013"
down_revision = "20260720_0012"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # This table is deliberately global: tenant identity is unknown before a
    # password is authenticated, and all API replicas must share the budget.
    op.execute(
        """
        CREATE TABLE login_rate_limits (
            limiter_key TEXT PRIMARY KEY,
            failure_count INTEGER NOT NULL DEFAULT 0 CHECK (failure_count >= 0),
            window_started_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            blocked_until TIMESTAMPTZ,
            last_seen_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_login_rate_limits_last_seen "
        "ON login_rate_limits (last_seen_at)"
    )
    op.execute(
        "GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE login_rate_limits "
        "TO contract_agent_runtime"
    )


def downgrade() -> None:
    op.drop_index("ix_login_rate_limits_last_seen", table_name="login_rate_limits")
    op.drop_table("login_rate_limits")
