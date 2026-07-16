"""Allow controlled cleanup of terminal canary control-plane records.

Revision ID: 20260716_0010
Revises: 20260710_0009
"""
from alembic import op

revision = "20260716_0010"
down_revision = "20260710_0009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "REVOKE DELETE ON TABLE deployments, shadow_observations "
        "FROM contract_agent_runtime"
    )
    op.execute(
        """
        CREATE OR REPLACE FUNCTION delete_iteration_canary_records(p_iteration_id text)
        RETURNS void
        LANGUAGE plpgsql
        SECURITY DEFINER
        SET search_path = pg_catalog, public
        AS $function$
        DECLARE
            active_tenant text := current_setting('app.tenant_id', true);
        BEGIN
            IF active_tenant IS NULL OR active_tenant = '' THEN
                RAISE EXCEPTION 'app.tenant_id is required';
            END IF;

            DELETE FROM public.shadow_observations AS observation
            USING public.deployments AS deployment
            WHERE observation.tenant_id = active_tenant
              AND deployment.tenant_id = active_tenant
              AND observation.deployment_id = deployment.deployment_id
              AND deployment.iteration_id = p_iteration_id;

            DELETE FROM public.deployments
            WHERE tenant_id = active_tenant
              AND iteration_id = p_iteration_id;
        END
        $function$
        """
    )
    op.execute(
        "REVOKE ALL ON FUNCTION delete_iteration_canary_records(text) FROM PUBLIC"
    )
    op.execute(
        "GRANT EXECUTE ON FUNCTION delete_iteration_canary_records(text) "
        "TO contract_agent_runtime"
    )


def downgrade() -> None:
    op.execute(
        "DROP FUNCTION IF EXISTS delete_iteration_canary_records(text)"
    )
