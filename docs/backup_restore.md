# PostgreSQL backup and recovery runbook

## Service objectives

- Pilot default RPO: 24 hours.
- Pilot default RTO: 4 hours.
- A production owner must lower these values when contract volume or legal obligations require it.
- A backup is not accepted until an isolated restore drill succeeds and both the SHA-256 digest and Alembic schema revision match the metadata.

## Create a local backup

Run with PowerShell 7.6.3 while the Compose PostgreSQL service is healthy:

```powershell
pwsh -File scripts/backup_postgres.ps1
```

The script creates a PostgreSQL custom-format dump and metadata containing its SHA-256
digest and current Alembic schema revision under
`backups/postgres/`. The directory is ignored by Git. Copy both files to encrypted,
versioned object storage after every run.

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
