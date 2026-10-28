<#
.SYNOPSIS
    Creates the PostgreSQL role and database used by the app, then seeds
    sample data. Run once after installing PostgreSQL.

.PARAMETER PgSuperuser
    The PostgreSQL superuser to connect as when creating the role/database.
    Defaults to "postgres".

.PARAMETER Seed
    If set, also populates the database with sample vendors, products,
    inventory and demand history after creating it.
#>
param(
    [string]$PgSuperuser = "postgres",
    [switch]$Seed
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
if (-not $root) { $root = Split-Path -Parent $PSScriptRoot }

Write-Host "Creating database and role (connecting as '$PgSuperuser')..." -ForegroundColor Cyan
Write-Host "You may be prompted for the postgres superuser password." -ForegroundColor Yellow

$sqlFile = Join-Path (Split-Path -Parent $PSScriptRoot) "db\create_database.sql"
& psql -U $PgSuperuser -h localhost -f $sqlFile
if ($LASTEXITCODE -ne 0) {
    throw "psql failed - check that PostgreSQL is running and '$PgSuperuser' is a valid superuser."
}
Write-Host "Database 'supply_chain' and role 'scm_user' are ready." -ForegroundColor Green

if ($Seed) {
    Write-Host ""
    Write-Host "Seeding sample data..." -ForegroundColor Cyan
    $backendDir = Join-Path (Split-Path -Parent $PSScriptRoot) "backend"
    Push-Location $backendDir
    try {
        & .\.venv\Scripts\python.exe -m app.db.seed
    } finally {
        Pop-Location
    }
    Write-Host "Seed complete." -ForegroundColor Green
}
