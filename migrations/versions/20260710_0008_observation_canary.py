"""Add tenant-scoped observation-only canary deployments.

Revision ID: 20260710_0008
Revises: 20260710_0007
"""
from alembic import op

revision = "20260710_0008"
down_revision = "20260710_0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "CREATE UNIQUE INDEX ux_iteration_runs_tenant_iteration_id "
        "ON iteration_runs (tenant_id, iteration_id)"
    )
    op.execute(
        """
        CREATE TABLE deployments (
            deployment_id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL
                DEFAULT current_setting('app.tenant_id', true)
                REFERENCES tenants(tenant_id),
            iteration_id TEXT NOT NULL,
            deployment_type TEXT NOT NULL DEFAULT 'observation_canary'
                CHECK (deployment_type = 'observation_canary'),
            status TEXT NOT NULL
                CHECK (status IN ('observing', 'ready', 'rollback_recommended')),
            traffic_percent DOUBLE PRECISION NOT NULL
                CHECK (traffic_percent >= 0 AND traffic_percent <= 100),
            min_observations INTEGER NOT NULL CHECK (min_observations >= 1),
            max_regression_rate DOUBLE PRECISION NOT NULL
                CHECK (max_regression_rate >= 0 AND max_regression_rate <= 1),
            max_latency_increase_ms DOUBLE PRECISION NOT NULL
                CHECK (max_latency_increase_ms >= 0),
            observation_count BIGINT NOT NULL DEFAULT 0,
            regression_count BIGINT NOT NULL DEFAULT 0,
            failure_count BIGINT NOT NULL DEFAULT 0,
            payload JSONB NOT NULL,
            created_at TIMESTAMPTZ NOT NULL,
            updated_at TIMESTAMPTZ NOT NULL,
            CONSTRAINT fk_deployments_tenant_iteration
                FOREIGN KEY (tenant_id, iteration_id)
                REFERENCES iteration_runs(tenant_id, iteration_id)
        )
        """
    )
    op.execute(
        "CREATE UNIQUE INDEX ux_deployments_tenant_deployment_id "
        "ON deployments (tenant_id, deployment_id)"
    )
    op.execute(
        "CREATE UNIQUE INDEX ux_deployments_active_iteration "
        "ON deployments (tenant_id, iteration_id) "
        "WHERE status IN ('observing', 'ready')"
    )
    op.execute(
        "CREATE INDEX ix_deployments_tenant_status_updated "
        "ON deployments (tenant_id, status, updated_at DESC)"
    )
    op.execute(
        """
        CREATE TABLE shadow_observations (
            id BIGSERIAL PRIMARY KEY,
            tenant_id TEXT NOT NULL
                DEFAULT current_setting('app.tenant_id', true)
                REFERENCES tenants(tenant_id),
            deployment_id TEXT NOT NULL,
            report_id TEXT NOT NULL,
            routing_key_hash TEXT NOT NULL,
            baseline_finding_count INTEGER NOT NULL,
            candidate_finding_count INTEGER NOT NULL,
            added_findings JSONB NOT NULL DEFAULT '[]'::jsonb,
            removed_findings JSONB NOT NULL DEFAULT '[]'::jsonb,
            baseline_latency_ms DOUBLE PRECISION,
            candidate_latency_ms DOUBLE PRECISION NOT NULL,
            latency_delta_ms DOUBLE PRECISION,
            regression BOOLEAN NOT NULL DEFAULT false,
            error_code TEXT,
            detail JSONB NOT NULL DEFAULT '{}'::jsonb,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            CONSTRAINT fk_shadow_observations_tenant_deployment
                FOREIGN KEY (tenant_id, deployment_id)
                REFERENCES deployments(tenant_id, deployment_id)
        )
        """
    )
    op.execute(
        "CREATE UNIQUE INDEX ux_shadow_observation_route "
        "ON shadow_observations (tenant_id, deployment_id, routing_key_hash)"
    )
    op.execute(
        "CREATE INDEX ix_shadow_observations_tenant_deployment_created "
        "ON shadow_observations (tenant_id, deployment_id, created_at DESC)"
    )

    for table_name in ("deployments", "shadow_observations"):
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

    op.execute(
        "GRANT SELECT, INSERT, UPDATE ON deployments TO contract_agent_runtime"
    )
    op.execute(
        "GRANT SELECT, INSERT ON shadow_observations TO contract_agent_runtime"
    )
    op.execute(
        "GRANT USAGE, SELECT, UPDATE ON shadow_observations_id_seq "
        "TO contract_agent_runtime"
    )


def downgrade() -> None:
    op.drop_table("shadow_observations")
    op.drop_table("deployments")
    op.drop_index("ux_iteration_runs_tenant_iteration_id", table_name="iteration_runs")
