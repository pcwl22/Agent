"""Add shared login-session revocation state.

Revision ID: 20260817_0016
Revises: 20260724_0015
"""
from alembic import op


revision = "20260817_0016"
down_revision = "20260724_0015"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE auth_sessions (
            session_id TEXT PRIMARY KEY,
            username TEXT NOT NULL,
            expires_at TIMESTAMPTZ NOT NULL,
            revoked_at TIMESTAMPTZ,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """
    )
    op.execute("CREATE INDEX ix_auth_sessions_expires_at ON auth_sessions (expires_at)")
    op.execute(
        "GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE auth_sessions TO contract_agent_runtime"
    )


def downgrade() -> None:
    op.drop_index("ix_auth_sessions_expires_at", table_name="auth_sessions")
    op.drop_table("auth_sessions")
