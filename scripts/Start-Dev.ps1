<#
.SYNOPSIS
    Starts the FastAPI backend (Uvicorn, with auto-reload) and the Vite
    dev server for the React frontend, each in its own PowerShell window.
    Each window's full console output is also persisted to a log file
    (backend\logs\backend.log and frontend\logs\frontend-dev.log), since
    the console windows themselves are ephemeral - closing one (or it
    crashing) loses everything that isn't also written to disk. These are
    process-level logs (startup errors, uvicorn/Vite's own output); they're
    separate from backend\logs\frontend_errors.log, which captures errors
    from inside the user's browser tab instead (see
    app/api/routes/client_errors.py and frontend/src/errorReporting.ts).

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

$backendLogDir = Join-Path $backend "logs"
$frontendLogDir = Join-Path $frontend "logs"
New-Item -ItemType Directory -Force -Path $backendLogDir | Out-Null
New-Item -ItemType Directory -Force -Path $frontendLogDir | Out-Null
$backendLog = Join-Path $backendLogDir "backend.log"
$frontendLog = Join-Path $frontendLogDir "frontend-dev.log"
$startMarker = "=== Start-Dev.ps1 run started $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') ==="

# These two logs are plain appended text (Tee-Object -Append below), with
# nothing to cap their size on its own, so they would otherwise grow
# forever across every run. Checked once here, at the start of each run:
# if a log has grown past the size limit, move it aside to <name>.log.old
# (overwriting any previous .old) and let this run start a fresh file.
# Keeps one prior generation per log, capped, with no extra dependency.
$maxLogBytes = 5MB
function Limit-LogSize {
    param(
        [string]$Path,
        [long]$MaxBytes
    )
    if (Test-Path $Path) {
        $currentSize = (Get-Item $Path).Length
        if ($currentSize -gt $MaxBytes) {
            $oldPath = "$Path.old"
            Move-Item -Path $Path -Destination $oldPath -Force
        }
    }
}
Limit-LogSize -Path $backendLog -MaxBytes $maxLogBytes
Limit-LogSize -Path $frontendLog -MaxBytes $maxLogBytes

# Each inner command (run inside the spawned window) is built as a plain
# string concatenation of single-quoted literal fragments (never
# interpolated, so "$_" stays exactly "$_" with no escaping needed) and
# small double-quoted fragments only where a variable actually needs to be
# substituted ($backend/$backendLog/$frontend/$frontendLog). No backticks,
# no comments mixed into the expression - both turned out to make this
# very fragile to get right blind, without a real PowerShell to test
# against. Piping through `ForEach-Object { $_.ToString() }` converts each
# pipeline object (plain string or ErrorRecord alike, from the `2>&1`
# stderr merge) into plain text before it reaches the console's default
# formatter - without it, a perfectly normal stderr line (uvicorn writes
# its own startup banner there by design) gets wrapped as a full
# ErrorRecord and rendered as a misleading "CategoryInfo ...
# NativeCommandError" block, even though nothing actually failed.
$backendRunLine = (
    'Set-Location ' + "'$backend'" + '; ' +
    '.\.venv\Scripts\Activate.ps1; ' +
    'uvicorn app.main:app --reload --host 0.0.0.0 --port 8000 2>&1 | ' +
    'ForEach-Object { $_.ToString() } | ' +
    'Tee-Object -FilePath ' + "'$backendLog'" + ' -Append'
)
$frontendRunLine = (
    'Set-Location ' + "'$frontend'" + '; ' +
    'npm run dev 2>&1 | ' +
    'ForEach-Object { $_.ToString() } | ' +
    'Tee-Object -FilePath ' + "'$frontendLog'" + ' -Append'
)

Write-Host "Starting backend (FastAPI/Uvicorn) on http://localhost:8000 ..." -ForegroundColor Cyan
Write-Host "  (console output is also being logged to $backendLog)" -ForegroundColor DarkGray
Add-Content -Path $backendLog -Value $startMarker
Start-Process powershell -ArgumentList @("-NoExit", "-Command", $backendRunLine)

Write-Host "Waiting for the backend to be ready before starting the frontend ..." -ForegroundColor Cyan
# This is a two-stage check. A previous version only did stage 1 (the raw
# TCP connect below) and called that good enough, but that turned out not
# to be true: the backend's listening socket can be open a little while
# before the FastAPI app has actually finished its own startup work
# (Base.metadata.create_all against Postgres) and is free to answer a
# request. A request that lands in that narrow gap can get a dropped or
# reset connection - and Vite's dev-server proxy reacts to that by quietly
# falling back to serving its own index.html instead of a clear error. That
# shows up in the browser as a confusing "got a non-JSON response" error on
# every dashboard panel at once, with nothing in backend.log to explain it,
# because the request never completed on the backend side either. Stage 2
# below closes that gap by polling a real HTTP request and only treating
# the backend as ready once it actually answers.
#
# Stage 1 (unchanged from before): a raw TCP connection attempt, fast,
# with none of the WinINet/proxy-auto-detection overhead that made an
# earlier Invoke-WebRequest-based version of this check slow on some
# networks (VPN, corporate) - uvicorn opens its listening socket within
# the first second or two of starting, so this is a quick first signal
# that something is there to talk to.
$backendReady = $false
$maxWaitSeconds = 45
$stopAt = (Get-Date).AddSeconds($maxWaitSeconds)
$portOpen = $false
while ((Get-Date) -lt $stopAt) {
    $client = New-Object System.Net.Sockets.TcpClient
    try {
        $connectTask = $client.ConnectAsync("127.0.0.1", 8000)
        if ($connectTask.Wait(500) -and $client.Connected) {
            $portOpen = $true
        }
    } catch {
        # Not up yet - expected during normal startup, just keep polling.
    } finally {
        $client.Close()
    }
    if ($portOpen) { break }
    Start-Sleep -Milliseconds 250
}

# Stage 2: now confirm the app itself answers, not just the socket. This
# uses System.Net.Http.HttpClient rather than Invoke-WebRequest -
# HttpClient is a separate .NET HTTP stack that does not go through
# WinINet, so it does not have the proxy auto-detection overhead that made
# Invoke-WebRequest slow here before, while still being a real HTTP
# request rather than a bare socket check.
if ($portOpen) {
    Add-Type -AssemblyName System.Net.Http
    $httpClient = New-Object System.Net.Http.HttpClient
    $httpClient.Timeout = [TimeSpan]::FromMilliseconds(500)
    while ((Get-Date) -lt $stopAt) {
        try {
            $response = $httpClient.GetAsync("http://127.0.0.1:8000/api/health").GetAwaiter().GetResult()
            if ($response.IsSuccessStatusCode) {
                $backendReady = $true
            }
        } catch {
            # Port's open but the app isn't answering a real request yet -
            # expected during the gap this stage exists to close, just keep
            # polling.
        }
        if ($backendReady) { break }
        Start-Sleep -Milliseconds 250
    }
    $httpClient.Dispose()
}

if ($backendReady) {
    Write-Host "Backend is up and answering requests." -ForegroundColor Green
} else {
    # Not fatal - the frontend still starts, and its own Vite dev-server
    # proxy will simply keep retrying /api calls until the backend answers.
    # This is the exact race that previously produced a confusing
    # "JSON.parse: unexpected character..." error with no indication of
    # why - the backend not yet being ready when the page loaded. Reloading
    # once the backend window shows "Application startup complete" resolves it.
    Write-Host "Backend didn't answer within ${maxWaitSeconds}s - starting the frontend anyway." -ForegroundColor Yellow
    Write-Host "Check backend\logs\backend.log if the dashboard shows errors after this." -ForegroundColor Yellow
}

Write-Host "Starting frontend (Vite) on http://localhost:5173 ..." -ForegroundColor Cyan
Write-Host "  (console output is also being logged to $frontendLog)" -ForegroundColor DarkGray
Add-Content -Path $frontendLog -Value $startMarker
Start-Process powershell -ArgumentList @("-NoExit", "-Command", $frontendRunLine)

Write-Host ""
Write-Host "Two PowerShell windows were opened: backend (port 8000) and frontend (port 5173)." -ForegroundColor Green
Write-Host "Open http://localhost:5173 once both have finished starting." -ForegroundColor Green
Write-Host "Make sure Ollama is running (ollama serve, or its background service) so the agents can narrate." -ForegroundColor Yellow
Write-Host ""
Write-Host "If something goes wrong, check (in order): backend\logs\backend.log (backend process/startup" -ForegroundColor DarkGray
Write-Host "issues), frontend\logs\frontend-dev.log (Vite dev-server issues), and" -ForegroundColor DarkGray
Write-Host "backend\logs\frontend_errors.log (errors that happened in the browser tab itself)." -ForegroundColor DarkGray
Write-Host "Each log is capped at $($maxLogBytes / 1MB)MB per run; once a log passes that size, the older" -ForegroundColor DarkGray
Write-Host "content is kept in a .old file (e.g. backend.log.old) alongside the current one." -ForegroundColor DarkGray
