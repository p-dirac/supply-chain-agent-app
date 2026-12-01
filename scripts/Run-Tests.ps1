<#
.SYNOPSIS
    Runs the backend pytest suite for the Supply Chain Agent Workflow app.

.DESCRIPTION
    Uses the existing backend\.venv virtual environment created by
    Setup.ps1. Pass -Install the first time (or after pulling changes that
    add test dependencies) to install backend\requirements-test.txt into
    that venv before running the tests. The test suite uses a throwaway
    SQLite database and mocked LLM calls, so Postgres and Ollama do not
    need to be running to run the tests.

.PARAMETER Install
    Install backend\requirements-test.txt (pytest, pytest-mock, httpx) into
    backend\.venv before running tests. Safe to pass every time; pip will
    just report the packages are already installed.

.PARAMETER PytestArgs
    Extra arguments to pass straight through to pytest, as one string.

.EXAMPLE
    .\scripts\Run-Tests.ps1

.EXAMPLE
    .\scripts\Run-Tests.ps1 -Install

.EXAMPLE
    .\scripts\Run-Tests.ps1 -PytestArgs "-k forecasting -v"

.EXAMPLE
    .\scripts\Run-Tests.ps1 -PytestArgs "tests/test_nodes.py"
#>

param(
    [switch]$Install,
    [string]$PytestArgs = ""
)

$ErrorActionPreference = "Stop"
$repoRoot = Split-Path -Parent $PSScriptRoot
$backend = Join-Path $repoRoot "backend"
$venvPython = Join-Path $backend ".venv\Scripts\python.exe"

Write-Host "=== Supply Chain Agent Workflow - backend tests ===" -ForegroundColor Cyan

if (-not (Test-Path $venvPython)) {
    throw "backend\.venv not found. Run .\scripts\Setup.ps1 first."
}

Push-Location $backend
try {
    if ($Install) {
        Write-Host ""
        Write-Host "Installing test dependencies (requirements-test.txt)..." -ForegroundColor Cyan
        & $venvPython -m pip install -r requirements-test.txt
        if ($LASTEXITCODE -ne 0) { throw "Failed to install backend\requirements-test.txt." }
    }

    & $venvPython -m pytest --version *>$null
    if ($LASTEXITCODE -ne 0) {
        throw "pytest is not installed in backend\.venv. Run .\scripts\Run-Tests.ps1 -Install first."
    }

    Write-Host ""
    Write-Host "Running pytest..." -ForegroundColor Cyan
    if ($PytestArgs -ne "") {
        $splitArgs = $PytestArgs -split '\s+'
        & $venvPython -m pytest @splitArgs
    } else {
        & $venvPython -m pytest
    }
    $exitCode = $LASTEXITCODE
} finally {
    Pop-Location
}

Write-Host ""
if ($exitCode -eq 0) {
    Write-Host "=== All tests passed ===" -ForegroundColor Green
} else {
    Write-Host "=== Tests failed (exit code $exitCode) ===" -ForegroundColor Red
}
exit $exitCode
