"""Add tenant-isolated contract uploads and agent execution metadata.

Revision ID: 20260928_0017
Revises: 20260817_0016
"""
from alembic import op


revision = "20260928_0017"
down_revision = "20260817_0016"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE contracts (
            contract_id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL DEFAULT current_setting('app.tenant_id', true)
                REFERENCES tenants(tenant_id),
            user_id TEXT NOT NULL,
            filename TEXT NOT NULL,
            contract_type TEXT NOT NULL DEFAULT 'unknown',
            status TEXT NOT NULL DEFAULT 'uploaded',
            file_path TEXT NOT NULL,
            sha256 TEXT NOT NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            CONSTRAINT uq_contracts_tenant_id UNIQUE (tenant_id, contract_id)
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_contracts_tenant_created "
        "ON contracts (tenant_id, created_at DESC, contract_id DESC)"
    )
    op.execute(
        """
        CREATE TABLE agent_executions (
            execution_id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL DEFAULT current_setting('app.tenant_id', true)
                REFERENCES tenants(tenant_id),
            contract_id TEXT NOT NULL,
            task_id TEXT NOT NULL,
            agent_name TEXT NOT NULL,
            input_summary TEXT NOT NULL DEFAULT '',
            output_summary TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL,
            duration_ms DOUBLE PRECISION,
            error TEXT NOT NULL DEFAULT '',
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            CONSTRAINT fk_execution_contract_tenant FOREIGN KEY (tenant_id, contract_id)
                REFERENCES contracts (tenant_id, contract_id)
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_agent_executions_tenant_task "
        "ON agent_executions (tenant_id, task_id, created_at)"
    )
    op.execute(
        "GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE contracts, agent_executions "
        "TO contract_agent_runtime"
    )
    for table in ("contracts", "agent_executions"):
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY tenant_isolation ON {table} FOR ALL "
            "USING (tenant_id = current_setting('app.tenant_id', true)) "
            "WITH CHECK (tenant_id = current_setting('app.tenant_id', true))"
        )


def downgrade() -> None:
    for table in ("agent_executions", "contracts"):
        op.execute(f"DROP POLICY tenant_isolation ON {table}")
        op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY")
        op.drop_table(table)
