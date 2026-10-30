[CmdletBinding()]
param(
    [string]$OutputDirectory = "backups/postgres",
    [string]$ContainerName = "contract-agent-postgres",
    [string]$DatabaseUser = "contract_agent",
    [string]$SourceDatabase = "contract_agent"
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
Set-Location $root

$timestamp = (Get-Date).ToUniversalTime().ToString("yyyyMMddTHHmmssZ")
$filename = "contract-agent-$timestamp.dump"
$containerPath = "/tmp/$filename"
$destinationRoot = [System.IO.Path]::GetFullPath($OutputDirectory, $root)
$destination = Join-Path $destinationRoot $filename

New-Item -ItemType Directory -Force -Path $destinationRoot | Out-Null

try {
    docker exec $ContainerName pg_dump `
        --username $DatabaseUser `
        --dbname $SourceDatabase `
        --format custom `
        --no-owner `
        --file $containerPath
    if ($LASTEXITCODE -ne 0) { throw "pg_dump failed" }

    docker cp "${ContainerName}:$containerPath" $destination
    if ($LASTEXITCODE -ne 0) { throw "docker cp failed" }
}
finally {
    docker exec $ContainerName rm -f $containerPath 2>$null
}

$hash = (Get-FileHash -Algorithm SHA256 -LiteralPath $destination).Hash.ToLowerInvariant()
$schemaRevision = (
    docker exec $ContainerName psql `
        --username $DatabaseUser `
        --dbname $SourceDatabase `
        --tuples-only `
        --no-align `
        --command "SELECT version_num FROM alembic_version;"
).Trim()
if ($LASTEXITCODE -ne 0 -or -not $schemaRevision) {
    throw "Unable to read the database schema revision."
}
$metadata = [ordered]@{
    schema = "contract-agent-postgres-backup/v1"
    created_at = (Get-Date).ToUniversalTime().ToString("o")
    database = $SourceDatabase
    includes_acl = $true
    format = "postgres-custom"
    schema_revision = $schemaRevision
    sha256 = $hash
    file = $filename
}
$metadataPath = "$destination.json"
$metadata | ConvertTo-Json | Set-Content -LiteralPath $metadataPath -Encoding utf8NoBOM

Write-Output "Backup: $destination"
Write-Output "Metadata: $metadataPath"
Write-Output "SHA256: $hash"
