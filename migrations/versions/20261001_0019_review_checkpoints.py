"""Owner-managed, tenant-isolated LangGraph checkpoint schema (postgres saver 3.1.2)."""
from alembic import op

revision = "20261001_0019"
down_revision = "20260929_0018"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE SCHEMA contract_checkpoints")
    op.execute("REVOKE ALL ON SCHEMA contract_checkpoints FROM PUBLIC")
    op.execute("GRANT USAGE ON SCHEMA contract_checkpoints TO contract_agent_runtime")
    op.execute("CREATE TABLE contract_checkpoints.checkpoint_migrations (v INTEGER PRIMARY KEY)")
    op.execute("INSERT INTO contract_checkpoints.checkpoint_migrations SELECT generate_series(0, 9)")
    op.execute("""CREATE TABLE contract_checkpoints.checkpoints (
        thread_id TEXT NOT NULL, checkpoint_ns TEXT NOT NULL DEFAULT '',
        checkpoint_id TEXT NOT NULL, parent_checkpoint_id TEXT, type TEXT,
        checkpoint JSONB NOT NULL, metadata JSONB NOT NULL DEFAULT '{}',
        PRIMARY KEY (thread_id, checkpoint_ns, checkpoint_id))""")
    op.execute("""CREATE TABLE contract_checkpoints.checkpoint_blobs (
        thread_id TEXT NOT NULL, checkpoint_ns TEXT NOT NULL DEFAULT '',
        channel TEXT NOT NULL, version TEXT NOT NULL, type TEXT NOT NULL, blob BYTEA,
        PRIMARY KEY (thread_id, checkpoint_ns, channel, version))""")
    op.execute("""CREATE TABLE contract_checkpoints.checkpoint_writes (
        thread_id TEXT NOT NULL, checkpoint_ns TEXT NOT NULL DEFAULT '',
        checkpoint_id TEXT NOT NULL, task_id TEXT NOT NULL, idx INTEGER NOT NULL,
        channel TEXT NOT NULL, type TEXT, blob BYTEA NOT NULL,
        task_path TEXT NOT NULL DEFAULT '',
        PRIMARY KEY (thread_id, checkpoint_ns, checkpoint_id, task_id, idx))""")
    op.execute("GRANT SELECT ON contract_checkpoints.checkpoint_migrations TO contract_agent_runtime")
    for table in ("checkpoints", "checkpoint_blobs", "checkpoint_writes"):
        op.execute(f"CREATE INDEX {table}_thread_id_idx ON contract_checkpoints.{table} (thread_id)")
        op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON contract_checkpoints.{table} TO contract_agent_runtime")
        op.execute(f"ALTER TABLE contract_checkpoints.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE contract_checkpoints.{table} FORCE ROW LEVEL SECURITY")
        op.execute(f"""CREATE POLICY tenant_isolation ON contract_checkpoints.{table}
            FOR ALL USING (split_part(thread_id, ':', 1) = current_setting('app.tenant_id', true))
            WITH CHECK (split_part(thread_id, ':', 1) = current_setting('app.tenant_id', true))""")


def downgrade() -> None:
    op.execute("DROP SCHEMA contract_checkpoints CASCADE")
