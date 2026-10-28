<#
.SYNOPSIS
    Drops and recreates all tables, then loads sample vendors, products,
    inventory, demand history, purchase orders and shipments for local
    development/demo purposes.
#>

$ErrorActionPreference = "Stop"
$backend = Join-Path (Split-Path -Parent $PSScriptRoot) "backend"

Push-Location $backend
try {
    & .\.venv\Scripts\python.exe -m app.db.seed
} finally {
    Pop-Location
}
