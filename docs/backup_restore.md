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

For a self-contained synthetic-data exercise covering paired database/filesystem
recovery, use `python -m scripts.verify_delivery` from the checkout. It builds
isolated images, creates its own resources and records cleanup outcomes; see
[delivery verification](delivery_verification.md). This does not replace the
production-backup recovery drill described below.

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

## Coordinated database and file recovery

A PostgreSQL dump includes business records, audit and checkpoints, but not the
contract files or job payloads. A recoverable backup set must include:

- The database dump, its existing digest/revision metadata, and the application image/version.
- A snapshot of `contract_agent_data` mounted at `/app/data`, including
  `contracts/` and `reports/job_payloads/` with their tenant subdirectories and any legacy paths.
- The separately managed authentication/signing material mounted from `data/secrets/`
  to `/run/secrets/contract-agent`, or a documented recovery reference in the secret manager.
- A file manifest recording relative paths, sizes and SHA-256 digests. Keep the manifest
  and all secret-bearing volume snapshots encrypted and access-controlled.

For a simple consistent backup, pause ingress and stop API/worker writers gracefully,
then take the database dump and data-volume snapshot during the same write-free window.
Also stop other import/admin writers. Avoid forced termination of active reviews; verify
that the processes have stopped before snapshotting. Keep PostgreSQL running for the
dump. Restart the existing services after the backup completes, without deleting volumes.
Online backups require a coordinated snapshot mechanism that has been tested against
file creation/deletion races; separately timed database/file copies are not evidence of consistency.

Restore drills must use an isolated Compose project, database and data volume. Restore
the paired files at the same application paths recorded in task/checkpoint data before
starting API or worker. Re-establish directory ownership for UID 10001 and the runtime
database login/secret through the deployment's credential recovery process. Do not rotate
the source deployment's credentials as part of a drill. Follow the migration and restricted
role checks above, then verify original contract reads, a queued/interrupted task, completed
report exports and tenant isolation. Record both database and file validation evidence.

Current frontend images dynamically resolve the backend through Docker's embedded
DNS (`127.0.0.11`), with a five-second cache validity and a shared upstream zone.
After the backend is attached to its network and becomes ready, verify recovery
through `/api/health/live`; a brief 502 during the restart window is possible.
The current delivery drill forces a changed backend IP and verifies that the
frontend container and Nginx workers stay unchanged throughout recovery.

Older frontend images with a fixed upstream address still need a reload after
backend recreation. Until those images are upgraded, use:

```powershell
docker compose -p YOUR_ISOLATED_PROJECT -f YOUR_RESTORE_COMPOSE exec -T frontend nginx -s reload
```

Then wait for `/api/health/live` and verify report reads/exports through the frontend.
A healthy backend alone does not prove that the proxy is reaching its current address.

### Payload retention and cleanup

Successful and permanently failed reviews clean up their task payloads; dead-letter jobs
retain payloads for manual retry until deleted or expired under
`JOB_DEAD_LETTER_RETENTION_DAYS` (default 30 days). Filesystem deletion failures are
recorded for retry through the existing cleanup queue. Workers perform reconciliation.
Original contract files and PostgreSQL checkpoint retention are separate concerns; task
payload cleanup does not imply those records have been removed.

Do not delete files by age alone: queued, retrying and checkpointed tasks reference exact
paths. Investigate an apparent orphan against contracts, jobs, checkpoints and cleanup
records in the same tenant. The current application does not provide an automatic orphan
contract/checkpoint purge. Define that retention separately and verify recovery before
removing material manually. JSON-only development backups must include the entire
`REPORT_STORE_DIR` (reports, jobs, links, execution/audit and cleanup records) and
`CONTRACT_STORE_DIR`; stop its single writer while copying.

## Managed backup controls

The local scripts are operational helpers, not a replacement for managed backups. A
production deployment must provide scheduled snapshots or `pgBackRest`/WAL archiving,
cross-account encrypted object storage, retention locks where required, KMS-managed keys,
restore alerts, and a recorded monthly recovery drill. Do not store encryption keys or
unencrypted dumps in this repository.
