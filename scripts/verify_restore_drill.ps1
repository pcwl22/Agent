[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [string]$BackupFile,

    [Parameter(Mandatory = $true)]
    [string]$RestoreDatabaseUrl,

    [string]$TargetDatabase = "contract_agent_restore_drill",
    [string]$ContainerName = "contract-agent-postgres",
    [string]$DatabaseUser = "contract_agent",
    [string]$Python = "python",
    [string]$EvidenceDirectory = "backups/postgres/restore-evidence"
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

if ($RestoreDatabaseUrl -notmatch "/contract_agent_restore_[A-Za-z0-9_?=&%-]+$") {
    throw "RestoreDatabaseUrl must target a database named contract_agent_restore_* ."
}

$root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
Set-Location $root
$evidenceRoot = [System.IO.Path]::GetFullPath($EvidenceDirectory, $root)
New-Item -ItemType Directory -Force -Path $evidenceRoot | Out-Null
$startedAt = (Get-Date).ToUniversalTime()

try {
    & pwsh -NoProfile -File (Join-Path $PSScriptRoot "restore_postgres_drill.ps1") `
        -BackupFile $BackupFile `
        -TargetDatabase $TargetDatabase `
        -ContainerName $ContainerName `
        -DatabaseUser $DatabaseUser `
        -ConfirmRestore
    if ($LASTEXITCODE -ne 0) { throw "restore_postgres_drill.ps1 failed" }

    $env:DATABASE_URL = $RestoreDatabaseUrl
    $env:TEST_DATABASE_URL = $RestoreDatabaseUrl
    $env:MIGRATION_DATABASE_URL = $RestoreDatabaseUrl

    & $Python -m alembic upgrade head
    if ($LASTEXITCODE -ne 0) { throw "Alembic verification failed" }

    & $Python -m pytest -q --basetemp (Join-Path $evidenceRoot "pytest-temp")
    if ($LASTEXITCODE -ne 0) { throw "PostgreSQL restore verification tests failed" }

    $status = "passed"
}
catch {
    $status = "failed"
    throw
}
finally {
    $finishedAt = (Get-Date).ToUniversalTime()
    $evidence = [ordered]@{
        schema = "contract-agent-restore-drill/v1"
        status = $status
        started_at = $startedAt.ToString("o")
        finished_at = $finishedAt.ToString("o")
        target_database = $TargetDatabase
        restore_database_url = ($RestoreDatabaseUrl -replace "://([^:]+):[^@]+@", '://${1}:***@')
        backup_file = [System.IO.Path]::GetFullPath($BackupFile)
        backup_sha256 = (Get-FileHash -Algorithm SHA256 -LiteralPath $BackupFile).Hash.ToLowerInvariant()
    }
    $evidencePath = Join-Path $evidenceRoot ("restore-drill-" + $finishedAt.ToString("yyyyMMddTHHmmssZ") + ".json")
    $evidence | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath $evidencePath -Encoding utf8NoBOM
    Write-Output "Restore evidence: $evidencePath"
}
