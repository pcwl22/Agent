"""Add tenant ownership and PostgreSQL row-level security.

Revision ID: 20260710_0006
Revises: 20260710_0005
"""
from alembic import op

revision = "20260710_0006"
down_revision = "20260710_0005"
branch_labels = None
depends_on = None


TENANT_TABLES = (
    "tenants",
    "reports",
    "review_jobs",
    "audit_logs",
    "real_eval_samples",
    "rule_candidates",
    "evaluation_runs",
    "rule_runtime_state",
    "rule_versions",
    "iteration_runs",
    "iteration_events",
    "iteration_approvals",
)

TENANT_INDEXES = (
    ("ix_reports_tenant_created", "reports", "tenant_id, created_at DESC", ""),
    (
        "ix_review_jobs_tenant_claim",
        "review_jobs",
        "tenant_id, status, lease_expires_at, created_at",
        "",
    ),
    (
        "ix_review_jobs_tenant_due",
        "review_jobs",
        "tenant_id, next_run_at, created_at",
        "WHERE status = 'queued'",
    ),
    (
        "ix_audit_logs_tenant_created",
        "audit_logs",
        "tenant_id, created_at DESC",
        "",
    ),
    (
        "ix_real_eval_samples_tenant_created",
        "real_eval_samples",
        "tenant_id, created_at DESC",
        "",
    ),
    (
        "ix_rule_candidates_tenant_status_created",
        "rule_candidates",
        "tenant_id, status, created_at DESC",
        "",
    ),
    (
        "ix_evaluation_runs_tenant_active_created",
        "evaluation_runs",
        "tenant_id, created_at DESC",
        "WHERE archived_at IS NULL",
    ),
    (
        "ix_rule_runtime_state_tenant_updated",
        "rule_runtime_state",
        "tenant_id, updated_at DESC",
        "",
    ),
    (
        "ix_rule_versions_tenant_created",
        "rule_versions",
        "tenant_id, created_at DESC",
        "",
    ),
    (
        "ix_iteration_runs_tenant_status_created",
        "iteration_runs",
        "tenant_id, status, created_at DESC",
        "",
    ),
    (
        "ix_iteration_events_tenant_iteration_id",
        "iteration_events",
        "tenant_id, iteration_id, id",
        "",
    ),
    (
        "ix_iteration_approvals_tenant_iteration_created",
        "iteration_approvals",
        "tenant_id, iteration_id, created_at",
        "",
    ),
)


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE tenants (
            tenant_id TEXT PRIMARY KEY,
            display_name TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'active',
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """
    )
    op.execute(
        """
        INSERT INTO tenants (tenant_id, display_name)
        VALUES ('default', 'Default tenant')
        ON CONFLICT (tenant_id) DO NOTHING
        """
    )

    for table_name in TENANT_TABLES[1:]:
        op.execute(
            f"ALTER TABLE {table_name} "
            "ADD COLUMN tenant_id TEXT DEFAULT 'default'"
        )
        op.execute(
            f"UPDATE {table_name} SET tenant_id = 'default' WHERE tenant_id IS NULL"
        )
        op.execute(f"ALTER TABLE {table_name} ALTER COLUMN tenant_id SET NOT NULL")
        op.execute(
            f"ALTER TABLE {table_name} ALTER COLUMN tenant_id "
            "SET DEFAULT current_setting('app.tenant_id', true)"
        )
        op.execute(
            f"ALTER TABLE {table_name} ADD CONSTRAINT fk_{table_name}_tenant "
            "FOREIGN KEY (tenant_id) REFERENCES tenants(tenant_id)"
        )

    # Idempotency is tenant-local. The global key used before this revision
    # would incorrectly reject the same client key in a different tenant.
    op.execute("DROP INDEX IF EXISTS ux_review_jobs_idempotency")
    op.execute(
        """
        CREATE UNIQUE INDEX ux_review_jobs_idempotency
        ON review_jobs (tenant_id, idempotency_scope, idempotency_key_hash)
        WHERE idempotency_key_hash IS NOT NULL
        """
    )

    for index_name, table_name, columns, predicate in TENANT_INDEXES:
        op.execute(
            f"CREATE INDEX {index_name} ON {table_name} ({columns}) {predicate}"
        )

    op.execute(
        """
        DO $migration$
        BEGIN
            IF NOT EXISTS (
                SELECT 1 FROM pg_roles WHERE rolname = 'contract_agent_runtime'
            ) THEN
                CREATE ROLE contract_agent_runtime;
            END IF;
        END
        $migration$
        """
    )
    op.execute(
        """
        ALTER ROLE contract_agent_runtime
        NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT
        NOREPLICATION NOBYPASSRLS
        """
    )
    op.execute("GRANT contract_agent_runtime TO CURRENT_USER")
    op.execute("GRANT USAGE ON SCHEMA public TO contract_agent_runtime")
    op.execute("GRANT SELECT ON TABLE tenants TO contract_agent_runtime")
    op.execute(
        "GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE "
        + ", ".join(TENANT_TABLES[1:])
        + " TO contract_agent_runtime"
    )
    op.execute(
        "REVOKE INSERT, UPDATE, DELETE ON TABLE tenants FROM contract_agent_runtime"
    )
    # Startup schema validation needs the revision, but the runtime role must
    # never be able to forge migration state.
    op.execute("GRANT SELECT ON TABLE alembic_version TO contract_agent_runtime")
    op.execute(
        "REVOKE INSERT, UPDATE, DELETE ON TABLE alembic_version "
        "FROM contract_agent_runtime"
    )
    op.execute(
        "GRANT USAGE, SELECT, UPDATE ON ALL SEQUENCES IN SCHEMA public "
        "TO contract_agent_runtime"
    )

    for table_name in TENANT_TABLES:
        op.execute(f"ALTER TABLE {table_name} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table_name} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"""
            CREATE POLICY tenant_isolation ON {table_name}
            FOR ALL
            USING (tenant_id = current_setting('app.tenant_id', true))
            WITH CHECK (tenant_id = current_setting('app.tenant_id', true))
            """
        )


def downgrade() -> None:
    for table_name in reversed(TENANT_TABLES):
        op.execute(f"DROP POLICY IF EXISTS tenant_isolation ON {table_name}")
        op.execute(f"ALTER TABLE {table_name} NO FORCE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table_name} DISABLE ROW LEVEL SECURITY")

    for index_name, table_name, _columns, _predicate in reversed(TENANT_INDEXES):
        op.drop_index(index_name, table_name=table_name)

    op.drop_index("ux_review_jobs_idempotency", table_name="review_jobs")
    op.execute(
        """
        CREATE UNIQUE INDEX ux_review_jobs_idempotency
        ON review_jobs (idempotency_scope, idempotency_key_hash)
        WHERE idempotency_key_hash IS NOT NULL
        """
    )

    for table_name in reversed(TENANT_TABLES[1:]):
        op.drop_constraint(f"fk_{table_name}_tenant", table_name, type_="foreignkey")
        op.drop_column(table_name, "tenant_id")

    op.drop_table("tenants")
    # Roles are cluster-wide while Alembic revisions are database-local. Keep
    # the hardened runtime role on downgrade so reverting a test database can
    # never remove a role still used by another database in the same cluster.
