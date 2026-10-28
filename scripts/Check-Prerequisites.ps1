<#
.SYNOPSIS
    Verifies that Python, Node.js, PostgreSQL (psql) and Ollama are
    installed and reachable before setup runs.
#>

$ErrorActionPreference = "Stop"

function Test-Command($name, $hint) {
    $cmd = Get-Command $name -ErrorAction SilentlyContinue
    if ($cmd) {
        Write-Host "[OK]   $name found ($($cmd.Source))" -ForegroundColor Green
        return $true
    } else {
        Write-Host "[MISS] $name not found on PATH. $hint" -ForegroundColor Red
        return $false
    }
}

Write-Host "Checking prerequisites for the Supply Chain Agent Workflow app..." -ForegroundColor Cyan
Write-Host ""

$ok = $true
$ok = (Test-Command "python" "Install Python 3.11+ from https://www.python.org/downloads/windows/ (check 'Add python.exe to PATH').") -and $ok

$pyLauncher = Get-Command py -ErrorAction SilentlyContinue
if ($pyLauncher) {
    $has312 = $false
    foreach ($ver in @("3.13", "3.12", "3.11")) {
        # py.exe writes "No suitable Python runtime found" to stderr and
        # exits non-zero for a version that isn't installed. With
        # $ErrorActionPreference = "Stop" (set at the top of this script),
        # that becomes a *terminating* error unless caught here - without
        # try/catch the whole script aborts on the first missing version
        # instead of trying the next one.
        try {
            & py "-$ver" -c "import sys" *>$null
            if ($LASTEXITCODE -eq 0) { $has312 = $true; break }
        } catch {
            continue
        }
    }
    if ($has312) {
        Write-Host "[OK]   A compatible Python (3.11-3.13) is available via the 'py' launcher." -ForegroundColor Green
    } else {
        Write-Host "[WARN] No Python 3.11-3.13 found via the 'py' launcher. Some backend dependencies (pydantic-core, psycopg2-binary) may lack prebuilt wheels for other versions. Install Python 3.12 from https://www.python.org/downloads/windows/ alongside your current one." -ForegroundColor Yellow
    }
} else {
    $verOutput = (& python -c "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}')" 2>$null)
    if ($verOutput -and [version]$verOutput -ge [version]"3.14") {
        Write-Host "[WARN] 'python' resolves to $verOutput, which is very new. Some backend dependencies (pydantic-core, psycopg2-binary) may not have prebuilt wheels for it yet. Installing Python 3.12 from https://www.python.org/downloads/windows/ (which also adds the 'py' launcher) will let Setup.ps1 pick it automatically." -ForegroundColor Yellow
    }
}
$ok = (Test-Command "node"   "Install Node.js 20 LTS from https://nodejs.org/.") -and $ok
$ok = (Test-Command "npm"    "Comes with Node.js.") -and $ok
$ok = (Test-Command "psql"   "Install PostgreSQL from https://www.postgresql.org/download/windows/ and add its 'bin' folder to PATH.") -and $ok
$ok = (Test-Command "ollama" "Install Ollama from https://ollama.com/download/windows.") -and $ok

Write-Host ""
if ($ok) {
    Write-Host "All prerequisites found." -ForegroundColor Green
} else {
    Write-Host "One or more prerequisites are missing - install them, open a new PowerShell window, and re-run this script." -ForegroundColor Yellow
}

# Quick reachability checks (non-fatal - services may just not be started yet)
try {
    Invoke-RestMethod -Uri "http://localhost:11434/api/tags" -TimeoutSec 2 -ErrorAction Stop | Out-Null
    Write-Host "[OK]   Ollama is running on http://localhost:11434" -ForegroundColor Green
} catch {
    Write-Host "[INFO] Ollama doesn't seem to be running yet. Start it with 'ollama serve' (or it may already run as a background service)." -ForegroundColor Yellow
}

try {
    $pgReady = & pg_isready 2>$null
    Write-Host "[INFO] $pgReady" -ForegroundColor Yellow
} catch {
    Write-Host "[INFO] Could not run pg_isready - make sure the PostgreSQL service is started (services.msc -> postgresql-x64-*)." -ForegroundColor Yellow
}
