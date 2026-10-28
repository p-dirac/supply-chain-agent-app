<#
.SYNOPSIS
    Starts the FastAPI backend (Uvicorn, with auto-reload) and the Vite
    dev server for the React frontend, each in its own PowerShell window.

.EXAMPLE
    .\scripts\Start-Dev.ps1
#>

$ErrorActionPreference = "Stop"
$repoRoot = Split-Path -Parent $PSScriptRoot
$backend = Join-Path $repoRoot "backend"
$frontend = Join-Path $repoRoot "frontend"

if (-not (Test-Path (Join-Path $backend ".venv\Scripts\python.exe"))) {
    throw "Backend virtual environment not found. Run .\scripts\Setup.ps1 first."
}
if (-not (Test-Path (Join-Path $frontend "node_modules"))) {
    throw "Frontend dependencies not installed. Run .\scripts\Setup.ps1 first."
}

Write-Host "Starting backend (FastAPI/Uvicorn) on http://localhost:8000 ..." -ForegroundColor Cyan
Start-Process powershell -ArgumentList @(
    "-NoExit", "-Command",
    "Set-Location '$backend'; .\.venv\Scripts\Activate.ps1; uvicorn app.main:app --reload --host 0.0.0.0 --port 8000"
)

Start-Sleep -Seconds 2

Write-Host "Starting frontend (Vite) on http://localhost:5173 ..." -ForegroundColor Cyan
Start-Process powershell -ArgumentList @(
    "-NoExit", "-Command",
    "Set-Location '$frontend'; npm run dev"
)

Write-Host ""
Write-Host "Two PowerShell windows were opened: backend (port 8000) and frontend (port 5173)." -ForegroundColor Green
Write-Host "Open http://localhost:5173 once both have finished starting." -ForegroundColor Green
Write-Host "Make sure Ollama is running ('ollama serve' or its background service) so the agents can narrate." -ForegroundColor Yellow
