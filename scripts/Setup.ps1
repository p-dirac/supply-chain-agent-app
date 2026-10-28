<#
.SYNOPSIS
    One-time setup for the Supply Chain Agent Workflow app on Windows 11:
    creates the Python virtual environment, installs backend and frontend
    dependencies, copies .env files, and pulls the Ollama model.

.EXAMPLE
    .\scripts\Setup.ps1
#>

$ErrorActionPreference = "Stop"
$repoRoot = Split-Path -Parent $PSScriptRoot
$backend = Join-Path $repoRoot "backend"
$frontend = Join-Path $repoRoot "frontend"

Write-Host "=== Supply Chain Agent Workflow - setup ===" -ForegroundColor Cyan

# --- .env files ------------------------------------------------------------
$backendEnv = Join-Path $backend ".env"
if (-not (Test-Path $backendEnv)) {
    Copy-Item (Join-Path $backend ".env.example") $backendEnv
    Write-Host "Created backend\.env from .env.example - edit it if your Postgres/Ollama settings differ." -ForegroundColor Yellow
}

$frontendEnv = Join-Path $frontend ".env"
if (-not (Test-Path $frontendEnv) -and (Test-Path (Join-Path $frontend ".env.example"))) {
    Copy-Item (Join-Path $frontend ".env.example") $frontendEnv
}

# --- Backend: venv + pip install -------------------------------------------
#
# pydantic-core, psycopg2-binary and a few other dependencies ship as
# prebuilt wheels only for Python versions that have been out long enough
# for maintainers to publish one. A brand-new Python release (e.g. 3.14)
# commonly has no wheel yet, so pip falls back to compiling from source,
# which needs a Rust toolchain and usually fails. Python 3.11-3.13 are
# well covered, so Setup.ps1 looks for one of those specifically via the
# "py" launcher instead of trusting whatever "python" happens to resolve
# to on PATH.
function Find-GoodPython {
    $pyLauncher = Get-Command py -ErrorAction SilentlyContinue
    if ($pyLauncher) {
        foreach ($ver in @("3.13", "3.12", "3.11")) {
            # py.exe writes to stderr and exits non-zero when a version isn't
            # installed. With $ErrorActionPreference = "Stop" (set at the top
            # of this script), that stderr output becomes a *terminating*
            # error unless it's wrapped in try/catch - without the try/catch
            # the whole script would abort on the first missing version
            # instead of falling through to the next one.
            try {
                & py "-$ver" -c "import sys" *>$null
                if ($LASTEXITCODE -eq 0) {
                    return @{ Exe = "py"; Args = @("-$ver"); Version = $ver }
                }
            } catch {
                continue
            }
        }
    }

    $pyCmd = Get-Command python -ErrorAction SilentlyContinue
    if (-not $pyCmd) {
        throw "No Python interpreter found. Install Python 3.12 from https://www.python.org/downloads/windows/ (this also installs the 'py' launcher)."
    }
    $verOutput = (& python -c "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}')").Trim()
    if ([version]$verOutput -ge [version]"3.14") {
        Write-Host "[WARN] 'python' resolves to Python $verOutput. Some dependencies (pydantic-core, psycopg2-binary) may not publish prebuilt wheels for it yet, and building them from source requires Rust + a C/C++ compiler." -ForegroundColor Yellow
        Write-Host "[WARN] For a smoother setup, install Python 3.12 from https://www.python.org/downloads/windows/, then delete backend\.venv and re-run this script." -ForegroundColor Yellow
    }
    return @{ Exe = "python"; Args = @(); Version = $verOutput }
}

Write-Host ""
Write-Host "Setting up backend (Python virtual environment)..." -ForegroundColor Cyan
Push-Location $backend
try {
    $py = Find-GoodPython
    Write-Host "Using Python $($py.Version) ($($py.Exe) $($py.Args -join ' '))" -ForegroundColor Cyan

    # If a venv already exists but was built with an incompatible Python
    # (e.g. a first attempt that picked up 3.14), recreate it.
    if (Test-Path ".venv") {
        $existingVer = (& .\.venv\Scripts\python.exe -c "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}')" 2>$null)
        if (-not $existingVer -or [version]$existingVer -ge [version]"3.14") {
            Write-Host "Existing .venv uses an incompatible Python ($existingVer) - recreating it..." -ForegroundColor Yellow
            Remove-Item -Recurse -Force ".venv"
        }
    }

    if (-not (Test-Path ".venv")) {
        & $py.Exe @($py.Args) -m venv .venv
        if ($LASTEXITCODE -ne 0) { throw "Failed to create the virtual environment." }
    }

    & .\.venv\Scripts\python.exe -m pip install --upgrade pip
    if ($LASTEXITCODE -ne 0) { throw "Failed to upgrade pip." }

    & .\.venv\Scripts\python.exe -m pip install -r requirements.txt
    if ($LASTEXITCODE -ne 0) {
        throw ("Failed to install backend dependencies. If the error mentions building 'pydantic-core' " +
               "(or another package) from source with Rust/maturin, your Python version is too new for " +
               "that package's prebuilt wheels. Install Python 3.12 from " +
               "https://www.python.org/downloads/windows/, delete backend\.venv, and re-run this script.")
    }
} finally {
    Pop-Location
}
Write-Host "Backend dependencies installed." -ForegroundColor Green

# --- Frontend: npm install ---------------------------------------------------
Write-Host ""
Write-Host "Setting up frontend (npm install)..." -ForegroundColor Cyan
Push-Location $frontend
try {
    npm install
    if ($LASTEXITCODE -ne 0) { throw "npm install failed - see the output above." }
} finally {
    Pop-Location
}
Write-Host "Frontend dependencies installed." -ForegroundColor Green

# --- Ollama model ------------------------------------------------------------
Write-Host ""
Write-Host "Pulling the qwen2.5:7b model via Ollama (this can take a while on first run)..." -ForegroundColor Cyan
$ollamaCmd = Get-Command ollama -ErrorAction SilentlyContinue
if ($ollamaCmd) {
    & ollama pull qwen2.5:7b
} else {
    Write-Host "Ollama CLI not found on PATH - install it from https://ollama.com/download/windows, then run:" -ForegroundColor Yellow
    Write-Host "    ollama pull qwen2.5:7b" -ForegroundColor Yellow
}

Write-Host ""
Write-Host "=== Setup complete ===" -ForegroundColor Green
Write-Host "Next steps:"
Write-Host "  1. Make sure PostgreSQL is running, then: .\scripts\Init-Database.ps1 -Seed"
Write-Host "  2. Start the app:                        .\scripts\Start-Dev.ps1"
