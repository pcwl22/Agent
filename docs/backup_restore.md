# PostgreSQL backup and recovery runbook

## Service objectives

- Pilot default RPO: 24 hours.
- Pilot default RTO: 4 hours.
- A production owner must lower these values when contract volume or legal obligations require it.
- A backup is not accepted until an isolated restore drill succeeds, the SHA-256 digest and Alembic schema revision match the metadata, and the restricted application role can read the restored data.

## Create a local backup

Run with PowerShell 7.6.3 while the Compose PostgreSQL service is healthy:

```powershell
pwsh -File scripts/backup_postgres.ps1
```

The script creates a PostgreSQL custom-format dump and metadata containing its SHA-256
digest and current Alembic schema revision under
`backups/postgres/`. The directory is ignored by Git. Copy both files to encrypted,
versioned object storage after every run.

Backups preserve table ACLs. The `contract_agent_runtime` permission role must exist
in the target PostgreSQL cluster before restoration; custom-format database dumps
do not create cluster-wide roles. Provision the roles through the application migrations
in a separate bootstrap database when restoring to a new cluster. Avoid `--no-acl`:
it removes the runtime grants even when row data and the schema revision match.
Older ACL-free dumps need their grants restored from the corresponding migrations
before application use; the restore script rejects a missing runtime schema grant.

Starting with schema `20261001_0019`, include the `contract_checkpoints` schema as
well as `public`. The scripts dump all application schemas by default. Restore
validation must compare checkpoint rows and verify access as the runtime role
with `app.tenant_id` set; an owner-only row count does not test tenant isolation.
Checkpoint DDL is managed by Alembic. Workers must not run saver schema setup or
receive schema CREATE privileges. Old checkpoint tables in `public` are retained
but are not used by the new tenant-prefixed checkpoint threads.

For an isolated container, pass `-ContainerName`, `-DatabaseUser`, and
`-SourceDatabase` to the backup script. The restore script accepts the first two
parameters and still restricts targets to `contract_agent_restore_*`.

## Isolated restore drill

Never restore a drill over `contract_agent`. The restore script rejects target names that
do not start with `contract_agent_restore_`.

```powershell
pwsh -File scripts/restore_postgres_drill.ps1 `
  -BackupFile backups/postgres/contract-agent-<timestamp>.dump `
  -TargetDatabase contract_agent_restore_monthly `
  -ConfirmRestore
```

After restore, run migrations and the PostgreSQL integration tests against the isolated
database. Delete the drill database only after the evidence has been recorded.
The restore script fails before reporting success when the restored `alembic_version`
does not exactly match `schema_revision` from the backup metadata.
It also checks schema access with `SET ROLE contract_agent_runtime`. Verify the
actual application report reads and exports after restoration, including the
contract/report filesystem stores; the database dump does not contain these files.

For a repeatable verification run, provide the isolated database URL and execute:

```powershell
pwsh -File scripts/verify_restore_drill.ps1 `
  -BackupFile backups/postgres/contract-agent-<timestamp>.dump `
  -RestoreDatabaseUrl "postgresql://contract_agent:<password>@127.0.0.1:55432/contract_agent_restore_monthly" `
  -TargetDatabase contract_agent_restore_monthly
```

The command restores the dump, runs `alembic upgrade head`, executes the full PostgreSQL
test suite, and writes a redacted restore evidence record under
`backups/postgres/restore-evidence/`. The database URL is never written with its password.

## Production controls

The local scripts are operational helpers, not a replacement for managed backups. A
production deployment must provide scheduled snapshots or `pgBackRest`/WAL archiving,
cross-account encrypted object storage, retention locks where required, KMS-managed keys,
restore alerts, and a recorded monthly recovery drill. Do not store encryption keys or
unencrypted dumps in this repository.
