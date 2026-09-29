"""Associate contract reviews with existing asynchronous review jobs.

Revision ID: 20260929_0018
Revises: 20260928_0017
"""
from alembic import op


revision = "20260929_0018"
down_revision = "20260928_0017"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE review_jobs ADD CONSTRAINT uq_review_jobs_tenant_job "
               "UNIQUE (tenant_id, job_id)")
    op.execute("""
        CREATE TABLE contract_task_links (
            task_id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL DEFAULT current_setting('app.tenant_id', true)
                REFERENCES tenants(tenant_id),
            contract_id TEXT NOT NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            CONSTRAINT fk_task_job_tenant FOREIGN KEY (tenant_id, task_id)
                REFERENCES review_jobs (tenant_id, job_id) ON DELETE CASCADE,
            CONSTRAINT fk_task_contract_tenant FOREIGN KEY (tenant_id, contract_id)
                REFERENCES contracts (tenant_id, contract_id)
        )
    """)
    op.execute("CREATE INDEX ix_contract_task_links_tenant_contract "
               "ON contract_task_links (tenant_id, contract_id)")
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE contract_task_links "
               "TO contract_agent_runtime")
    op.execute("ALTER TABLE contract_task_links ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE contract_task_links FORCE ROW LEVEL SECURITY")
    op.execute("CREATE POLICY tenant_isolation ON contract_task_links FOR ALL "
               "USING (tenant_id = current_setting('app.tenant_id', true)) "
               "WITH CHECK (tenant_id = current_setting('app.tenant_id', true))")


def downgrade() -> None:
    op.execute("DROP POLICY tenant_isolation ON contract_task_links")
    op.execute("ALTER TABLE contract_task_links NO FORCE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE contract_task_links DISABLE ROW LEVEL SECURITY")
    op.drop_table("contract_task_links")
    op.execute("ALTER TABLE review_jobs DROP CONSTRAINT uq_review_jobs_tenant_job")
