"""Add tenant-scoped append-only audit hash chains.

Revision ID: 20260710_0007
Revises: 20260710_0006
"""
from alembic import op

revision = "20260710_0007"
down_revision = "20260710_0006"
branch_labels = None
depends_on = None


APPEND_FUNCTION_ARGUMENTS = (
    "text, text, text, jsonb, text, text, text, text, text"
)


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS pgcrypto")
    for statement in (
        "ALTER TABLE audit_logs ADD COLUMN tenant_sequence BIGINT",
        "ALTER TABLE audit_logs ADD COLUMN prev_hash TEXT",
        "ALTER TABLE audit_logs ADD COLUMN event_hash TEXT",
        "ALTER TABLE audit_logs ADD COLUMN actor_id TEXT",
        "ALTER TABLE audit_logs ADD COLUMN credential_id TEXT",
        "ALTER TABLE audit_logs ADD COLUMN request_id TEXT",
        "ALTER TABLE audit_logs ADD COLUMN request_method TEXT",
        "ALTER TABLE audit_logs ADD COLUMN request_path TEXT",
    ):
        op.execute(statement)

    # 0006 forces RLS even for the table owner. Temporarily lift FORCE (RLS
    # remains enabled for ordinary roles) so the migration owner can backfill
    # every tenant rather than only the current session tenant.
    op.execute("ALTER TABLE audit_logs NO FORCE ROW LEVEL SECURITY")

    op.execute(
        """
        CREATE TABLE audit_chain_heads (
            tenant_id TEXT PRIMARY KEY REFERENCES tenants(tenant_id),
            last_sequence BIGINT NOT NULL DEFAULT 0,
            last_event_hash TEXT NOT NULL DEFAULT repeat('0', 64),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """
    )

    op.execute(
        """
        CREATE FUNCTION compute_audit_event_hash(
            p_tenant_id TEXT,
            p_tenant_sequence BIGINT,
            p_prev_hash TEXT,
            p_action TEXT,
            p_resource_type TEXT,
            p_resource_id TEXT,
            p_detail JSONB,
            p_actor_id TEXT,
            p_credential_id TEXT,
            p_request_id TEXT,
            p_request_method TEXT,
            p_request_path TEXT,
            p_created_at TIMESTAMPTZ
        ) RETURNS TEXT
        LANGUAGE SQL
        IMMUTABLE
        PARALLEL SAFE
        SET search_path = pg_catalog, pg_temp
        AS $hash$
            SELECT encode(
                public.digest(
                    convert_to(
                        jsonb_build_object(
                            'action', p_action,
                            'actor_id', p_actor_id,
                            'created_at', to_char(
                                p_created_at AT TIME ZONE 'UTC',
                                'YYYY-MM-DD"T"HH24:MI:SS.US"Z"'
                            ),
                            'credential_id', p_credential_id,
                            'detail', COALESCE(p_detail, '{}'::jsonb),
                            'prev_hash', p_prev_hash,
                            'request_id', p_request_id,
                            'request_method', p_request_method,
                            'request_path', p_request_path,
                            'resource_id', p_resource_id,
                            'resource_type', p_resource_type,
                            'tenant_id', p_tenant_id,
                            'tenant_sequence', p_tenant_sequence
                        )::text,
                        'UTF8'
                    ),
                    'sha256'
                ),
                'hex'
            )
        $hash$
        """
    )

    # Preserve every legacy row and assign a deterministic chain ordered by
    # its original timestamp and global id within each tenant.
    op.execute(
        """
        DO $backfill$
        DECLARE
            event RECORD;
            active_tenant TEXT := NULL;
            sequence_value BIGINT := 0;
            previous_hash TEXT := repeat('0', 64);
            computed_hash TEXT;
        BEGIN
            FOR event IN
                SELECT id, tenant_id, action, resource_type, resource_id,
                       detail, created_at
                FROM audit_logs
                ORDER BY tenant_id, created_at, id
            LOOP
                IF active_tenant IS DISTINCT FROM event.tenant_id THEN
                    active_tenant := event.tenant_id;
                    sequence_value := 0;
                    previous_hash := repeat('0', 64);
                END IF;
                sequence_value := sequence_value + 1;
                computed_hash := compute_audit_event_hash(
                    event.tenant_id,
                    sequence_value,
                    previous_hash,
                    event.action,
                    event.resource_type,
                    event.resource_id,
                    event.detail,
                    event.detail ->> 'actor_id',
                    event.detail ->> 'credential_id',
                    event.detail ->> 'request_id',
                    event.detail ->> 'request_method',
                    event.detail ->> 'request_path',
                    event.created_at
                );
                UPDATE audit_logs
                SET tenant_sequence = sequence_value,
                    prev_hash = previous_hash,
                    event_hash = computed_hash,
                    actor_id = detail ->> 'actor_id',
                    credential_id = detail ->> 'credential_id',
                    request_id = detail ->> 'request_id',
                    request_method = detail ->> 'request_method',
                    request_path = detail ->> 'request_path'
                WHERE id = event.id;
                previous_hash := computed_hash;
            END LOOP;
        END
        $backfill$
        """
    )
    for column_name in ("tenant_sequence", "prev_hash", "event_hash"):
        op.execute(
            f"ALTER TABLE audit_logs ALTER COLUMN {column_name} SET NOT NULL"
        )
    op.execute(
        """
        INSERT INTO audit_chain_heads (
            tenant_id, last_sequence, last_event_hash, updated_at
        )
        SELECT DISTINCT ON (tenant_id)
            tenant_id, tenant_sequence, event_hash, now()
        FROM audit_logs
        ORDER BY tenant_id, tenant_sequence DESC
        """
    )
    op.execute("ALTER TABLE audit_logs FORCE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE audit_chain_heads ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE audit_chain_heads FORCE ROW LEVEL SECURITY")
    op.execute(
        """
        CREATE POLICY tenant_isolation ON audit_chain_heads
        FOR ALL
        USING (tenant_id = current_setting('app.tenant_id', true))
        WITH CHECK (tenant_id = current_setting('app.tenant_id', true))
        """
    )
    op.execute(
        "CREATE UNIQUE INDEX ux_audit_logs_tenant_sequence "
        "ON audit_logs (tenant_id, tenant_sequence)"
    )

    op.execute(
        """
        CREATE FUNCTION append_audit_event(
            p_action TEXT,
            p_resource_type TEXT,
            p_resource_id TEXT,
            p_detail JSONB DEFAULT '{}'::jsonb,
            p_actor_id TEXT DEFAULT NULL,
            p_credential_id TEXT DEFAULT NULL,
            p_request_id TEXT DEFAULT NULL,
            p_request_method TEXT DEFAULT NULL,
            p_request_path TEXT DEFAULT NULL
        ) RETURNS public.audit_logs
        LANGUAGE plpgsql
        SECURITY DEFINER
        SET search_path = pg_catalog, pg_temp
        AS $append$
        DECLARE
            tenant_value TEXT;
            next_sequence BIGINT;
            previous_hash TEXT;
            created_value TIMESTAMPTZ := clock_timestamp();
            hash_value TEXT;
            inserted_event public.audit_logs%ROWTYPE;
        BEGIN
            tenant_value := NULLIF(current_setting('app.tenant_id', true), '');
            IF tenant_value IS NULL THEN
                RAISE EXCEPTION 'app.tenant_id must be set before appending an audit event';
            END IF;
            IF NULLIF(btrim(p_action), '') IS NULL
               OR NULLIF(btrim(p_resource_type), '') IS NULL
               OR NULLIF(btrim(p_resource_id), '') IS NULL THEN
                RAISE EXCEPTION 'audit action and resource identifiers must be non-empty';
            END IF;

            INSERT INTO public.audit_chain_heads (tenant_id)
            VALUES (tenant_value)
            ON CONFLICT (tenant_id) DO NOTHING;

            SELECT last_sequence + 1, last_event_hash
            INTO next_sequence, previous_hash
            FROM public.audit_chain_heads
            WHERE tenant_id = tenant_value
            FOR UPDATE;

            hash_value := public.compute_audit_event_hash(
                tenant_value,
                next_sequence,
                previous_hash,
                p_action,
                p_resource_type,
                p_resource_id,
                COALESCE(p_detail, '{}'::jsonb),
                p_actor_id,
                p_credential_id,
                p_request_id,
                p_request_method,
                p_request_path,
                created_value
            );

            INSERT INTO public.audit_logs (
                tenant_id, tenant_sequence, prev_hash, event_hash,
                action, resource_type, resource_id, detail,
                actor_id, credential_id, request_id, request_method,
                request_path, created_at
            ) VALUES (
                tenant_value, next_sequence, previous_hash, hash_value,
                p_action, p_resource_type, p_resource_id,
                COALESCE(p_detail, '{}'::jsonb), p_actor_id, p_credential_id,
                p_request_id, p_request_method, p_request_path, created_value
            )
            RETURNING * INTO inserted_event;

            UPDATE public.audit_chain_heads
            SET last_sequence = next_sequence,
                last_event_hash = hash_value,
                updated_at = created_value
            WHERE tenant_id = tenant_value;

            RETURN inserted_event;
        END
        $append$
        """
    )

    op.execute(
        """
        CREATE FUNCTION reject_audit_log_mutation() RETURNS trigger
        LANGUAGE plpgsql
        SET search_path = pg_catalog, public
        AS $reject$
        BEGIN
            RAISE EXCEPTION 'audit_logs is append-only; % is forbidden', TG_OP;
        END
        $reject$
        """
    )
    op.execute(
        """
        CREATE TRIGGER audit_logs_append_only
        BEFORE UPDATE OR DELETE OR TRUNCATE ON audit_logs
        FOR EACH STATEMENT EXECUTE FUNCTION reject_audit_log_mutation()
        """
    )

    op.execute(
        "REVOKE INSERT, UPDATE, DELETE, TRUNCATE ON audit_logs "
        "FROM contract_agent_runtime"
    )
    op.execute("GRANT SELECT ON audit_chain_heads TO contract_agent_runtime")
    op.execute(
        "REVOKE ALL ON FUNCTION append_audit_event("
        + APPEND_FUNCTION_ARGUMENTS
        + ") FROM PUBLIC"
    )
    op.execute(
        "GRANT EXECUTE ON FUNCTION append_audit_event("
        + APPEND_FUNCTION_ARGUMENTS
        + ") TO contract_agent_runtime"
    )
    op.execute(
        "REVOKE ALL ON FUNCTION compute_audit_event_hash("
        "text, bigint, text, text, text, text, jsonb, text, text, text, text, text, timestamptz"
        ") FROM PUBLIC"
    )
    op.execute(
        "GRANT EXECUTE ON FUNCTION compute_audit_event_hash("
        "text, bigint, text, text, text, text, jsonb, text, text, text, text, text, timestamptz"
        ") TO contract_agent_runtime"
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS audit_logs_append_only ON audit_logs")
    op.execute("DROP FUNCTION IF EXISTS reject_audit_log_mutation()")
    op.execute(
        "DROP FUNCTION IF EXISTS append_audit_event("
        + APPEND_FUNCTION_ARGUMENTS
        + ")"
    )
    op.drop_index("ux_audit_logs_tenant_sequence", table_name="audit_logs")
    op.execute("DROP POLICY IF EXISTS tenant_isolation ON audit_chain_heads")
    op.drop_table("audit_chain_heads")
    op.execute(
        "DROP FUNCTION IF EXISTS compute_audit_event_hash("
        "text, bigint, text, text, text, text, jsonb, text, text, text, text, text, timestamptz"
        ")"
    )
    for column_name in (
        "request_path",
        "request_method",
        "request_id",
        "credential_id",
        "actor_id",
        "event_hash",
        "prev_hash",
        "tenant_sequence",
    ):
        op.drop_column("audit_logs", column_name)
    op.execute(
        "GRANT SELECT, INSERT, UPDATE, DELETE ON audit_logs "
        "TO contract_agent_runtime"
    )
