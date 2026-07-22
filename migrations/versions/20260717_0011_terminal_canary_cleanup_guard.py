"""Require terminal iterations inside the canary cleanup function.

Revision ID: 20260717_0011
Revises: 20260716_0010
"""
from alembic import op

revision = "20260717_0011"
down_revision = "20260716_0010"
branch_labels = None
depends_on = None


_BASE_FUNCTION = """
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

    {terminal_guard}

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


def upgrade() -> None:
    op.execute(
        _BASE_FUNCTION.format(
            terminal_guard="""
    IF NOT EXISTS (
        SELECT 1
        FROM public.iteration_runs
        WHERE tenant_id = active_tenant
          AND iteration_id = p_iteration_id
          AND status NOT IN ('pending', 'evaluating')
    ) THEN
        RAISE EXCEPTION 'terminal iteration is required for canary cleanup'
            USING ERRCODE = 'check_violation';
    END IF;
            """.strip()
        )
    )


def downgrade() -> None:
    op.execute(_BASE_FUNCTION.format(terminal_guard=""))
