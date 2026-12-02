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

function Resolve-Psql {
    # Already on PATH (covers Windows PowerShell 5.1 profiles that added it,
    # and PowerShell 7 sessions where it genuinely is on PATH).
    $cmd = Get-Command psql -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }

    # PowerShell 7 does not always inherit the same PATH Windows PowerShell
    # 5.1 sessions have (new shell, new process environment), so psql can be
    # "missing" in pwsh even though it works fine in powershell.exe. Fall
    # back to searching the standard PostgreSQL install locations.
    $candidates = @()
    foreach ($base in @("C:\Program Files\PostgreSQL", "C:\Program Files (x86)\PostgreSQL")) {
        if (Test-Path $base) {
            $candidates += Get-ChildItem -Path $base -Directory -ErrorAction SilentlyContinue |
                Sort-Object Name -Descending |
                ForEach-Object { Join-Path $_.FullName "bin\psql.exe" }
        }
    }
    foreach ($path in $candidates) {
        if (Test-Path $path) { return $path }
    }

    throw "psql was not found on PATH or in the standard PostgreSQL install folders (C:\Program Files\PostgreSQL\<version>\bin). Install PostgreSQL, or add its bin folder to PATH, then try again."
}

$psqlPath = Resolve-Psql

Write-Host "Creating database and role (connecting as '$PgSuperuser')..." -ForegroundColor Cyan
Write-Host "You may be prompted for the postgres superuser password." -ForegroundColor Yellow

$sqlFile = Join-Path (Split-Path -Parent $PSScriptRoot) "db\create_database.sql"
& $psqlPath -U $PgSuperuser -h localhost -f $sqlFile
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
