[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [string]$BackupFile,

    [string]$TargetDatabase = "contract_agent_restore_drill",

    [string]$ContainerName = "contract-agent-postgres",
    [string]$DatabaseUser = "contract_agent",

    [switch]$ConfirmRestore
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

if (-not $ConfirmRestore) {
    throw "Pass -ConfirmRestore to create or replace the isolated restore database."
}
if ($TargetDatabase -notmatch '^contract_agent_restore_[A-Za-z0-9_]+$') {
    throw "TargetDatabase must start with contract_agent_restore_."
}

$root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$source = (Resolve-Path -LiteralPath $BackupFile).Path
$expectedMetadata = "$source.json"
if (-not (Test-Path -LiteralPath $expectedMetadata)) {
    throw "Backup SHA256 metadata is required: $expectedMetadata"
}
$metadata = Get-Content -LiteralPath $expectedMetadata -Raw -Encoding utf8 | ConvertFrom-Json
$expectedHash = [string]$metadata.sha256
if ($expectedHash -notmatch '^[a-fA-F0-9]{64}$') {
    throw "Backup SHA256 metadata is invalid."
}
$actualHash = (Get-FileHash -Algorithm SHA256 -LiteralPath $source).Hash.ToLowerInvariant()
if ($actualHash -ne $expectedHash.ToLowerInvariant()) {
    throw "Backup SHA256 does not match its metadata."
}
$expectedSchemaRevision = ""
if ($metadata.PSObject.Properties.Name -contains "schema_revision") {
    $expectedSchemaRevision = ([string]$metadata.schema_revision).Trim()
}
if ($expectedSchemaRevision -notmatch '^[A-Za-z0-9_]+$') {
    throw "Backup schema revision metadata is invalid."
}

Set-Location $root
$containerPath = "/tmp/contract-agent-restore-$([guid]::NewGuid().ToString('N')).dump"

try {
    docker cp $source "${ContainerName}:$containerPath"
    if ($LASTEXITCODE -ne 0) { throw "docker cp failed" }

    docker exec $ContainerName psql `
        --username $DatabaseUser `
        --dbname postgres `
        --set ON_ERROR_STOP=1 `
        --command "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = '$TargetDatabase' AND pid <> pg_backend_pid();"
    if ($LASTEXITCODE -ne 0) { throw "failed to terminate restore database sessions" }

    docker exec $ContainerName dropdb `
        --username $DatabaseUser `
        --if-exists $TargetDatabase
    if ($LASTEXITCODE -ne 0) { throw "dropdb failed" }

    docker exec $ContainerName createdb `
        --username $DatabaseUser $TargetDatabase
    if ($LASTEXITCODE -ne 0) { throw "createdb failed" }

    docker exec $ContainerName pg_restore `
        --username $DatabaseUser `
        --dbname $TargetDatabase `
        --no-owner `
        --exit-on-error $containerPath
    if ($LASTEXITCODE -ne 0) { throw "pg_restore failed" }

    $restoredSchemaRevision = docker exec $ContainerName psql `
        --username $DatabaseUser `
        --dbname $TargetDatabase `
        --tuples-only `
        --no-align `
        --command "SELECT version_num FROM alembic_version;"
    if ($LASTEXITCODE -ne 0) { throw "restored schema verification failed" }
    $restoredSchemaRevision = ($restoredSchemaRevision | Out-String).Trim()
    if ($restoredSchemaRevision -ne $expectedSchemaRevision) {
        throw (
            "Restored schema revision does not match backup metadata: " +
            "expected '$expectedSchemaRevision', got '$restoredSchemaRevision'."
        )
    }
    docker exec $ContainerName psql `
        --username $DatabaseUser `
        --dbname $TargetDatabase `
        --set ON_ERROR_STOP=1 `
        --command "SET ROLE contract_agent_runtime; SELECT version_num FROM alembic_version; RESET ROLE;" | Out-Null
    if ($LASTEXITCODE -ne 0) {
        throw "Restored runtime permissions are missing. Use an ACL-preserving backup and provision the runtime role before restore."
    }
}
finally {
    docker exec $ContainerName rm -f $containerPath 2>$null
}

Write-Output "Restore drill completed: $TargetDatabase"
