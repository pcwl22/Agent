# Runs the PostgreSQL integration tests against a disposable container.
#
# CI always has a PostgreSQL service, but locally the suite skips those tests
# unless TEST_DATABASE_URL is set. This script starts a throw-away database,
# applies migrations, runs pytest, and removes the container again.
#
#   pwsh scripts/run_postgres_tests.ps1
#   pwsh scripts/run_postgres_tests.ps1 -TestPath tests/test_postgres_store_guards.py
#   pwsh scripts/run_postgres_tests.ps1 -Keep        # keep the container for inspection
param(
    [int]$Port = 15442,
    [string]$TestPath = "tests",
    [switch]$Keep
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

$image = "postgres@sha256:57c72fd2a128e416c7fcc499958864df5301e940bca0a56f58fddf30ffc07777"
$container = "contract-agent-tests-pg"
$password = "integration-test-password"
$database = "contract_agent_test"
$url = "postgresql://contract_agent:$password@127.0.0.1:$Port/$database"

$python = Join-Path $root ".venv/Scripts/python.exe"
if (-not (Test-Path $python)) {
    $python = "python"
}

docker info *> $null
if ($LASTEXITCODE -ne 0) {
    throw "Docker is not running; start Docker Desktop or pass TEST_DATABASE_URL to pytest directly."
}

$existing = docker ps -a --filter "name=^/$container$" --format "{{.Names}}"
if ($existing) {
    docker rm -f $container *> $null
}

try {
    Write-Host "starting $container on 127.0.0.1:$Port ..."
    docker run -d --name $container `
        -e "POSTGRES_DB=$database" `
        -e "POSTGRES_USER=contract_agent" `
        -e "POSTGRES_PASSWORD=$password" `
        -p "127.0.0.1:${Port}:5432" `
        $image *> $null

    $ready = $false
    for ($i = 0; $i -lt 60; $i++) {
        docker exec $container pg_isready -U contract_agent -d $database *> $null
        if ($LASTEXITCODE -eq 0) { $ready = $true; break }
        Start-Sleep -Seconds 1
    }
    if (-not $ready) { throw "PostgreSQL did not become ready within 60s" }

    $env:DATABASE_URL = $url
    $env:TEST_DATABASE_URL = $url
    $env:APP_ENVIRONMENT = "development"
    # Keep pytest temp files inside the workspace: a broken ACL on the shared
    # %TEMP%\pytest-of-* directory otherwise fails every tmp_path fixture.
    $temp = Join-Path $root "artifacts/pytest-pg"
    New-Item -ItemType Directory -Force $temp | Out-Null
    $env:TEMP = $temp
    $env:TMP = $temp

    Write-Host "applying migrations ..."
    & $python -m alembic upgrade head
    if ($LASTEXITCODE -ne 0) { throw "alembic upgrade head failed" }

    $paths = @(foreach ($item in ($TestPath -split '[,;\s]+' | Where-Object { $_ })) {
        if ($item -match '[*?\[]') {
            Get-ChildItem $item -ErrorAction SilentlyContinue | ForEach-Object { $_.FullName }
        } else {
            $item
        }
    })
    Write-Host "running pytest $($paths -join ' ') ..."
    & $python -m pytest @paths -q
    $exit = $LASTEXITCODE
}
finally {
    if (-not $Keep) {
        docker rm -f $container *> $null
        Write-Host "removed $container"
    } else {
        Write-Host "kept $container; TEST_DATABASE_URL=$url"
    }
}

exit $exit
