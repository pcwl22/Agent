"""Persist filesystem cleanup work before deleting database job rows.

Revision ID: 20260723_0014
Revises: 20260722_0013
"""
from alembic import op


revision = "20260723_0014"
down_revision = "20260722_0013"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE job_payload_cleanups (
            tenant_id TEXT NOT NULL REFERENCES tenants(tenant_id) ON DELETE CASCADE,
            cleanup_id TEXT NOT NULL,
            payload_path TEXT NOT NULL,
            report_id TEXT,
            attempts INTEGER NOT NULL DEFAULT 0 CHECK (attempts >= 0),
            next_attempt_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            last_error TEXT,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            PRIMARY KEY (tenant_id, cleanup_id)
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_job_payload_cleanups_due "
        "ON job_payload_cleanups (tenant_id, next_attempt_at, created_at)"
    )
    op.execute("ALTER TABLE job_payload_cleanups ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE job_payload_cleanups FORCE ROW LEVEL SECURITY")
    op.execute(
        """
        CREATE POLICY tenant_isolation ON job_payload_cleanups
        FOR ALL
        USING (tenant_id = current_setting('app.tenant_id', true))
        WITH CHECK (tenant_id = current_setting('app.tenant_id', true))
        """
    )
    op.execute(
        "GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE job_payload_cleanups "
        "TO contract_agent_runtime"
    )


def downgrade() -> None:
    op.execute("DROP POLICY IF EXISTS tenant_isolation ON job_payload_cleanups")
    op.execute("ALTER TABLE job_payload_cleanups NO FORCE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE job_payload_cleanups DISABLE ROW LEVEL SECURITY")
    op.drop_index("ix_job_payload_cleanups_due", table_name="job_payload_cleanups")
    op.drop_table("job_payload_cleanups")
