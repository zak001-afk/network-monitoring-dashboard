$ErrorActionPreference = 'Stop'

$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$python = Join-Path $root '.venv\Scripts\python.exe'
$url = 'http://127.0.0.1:8000'

try {
    if (-not (Test-Path -LiteralPath $python)) {
        throw "Python virtual environment not found: $python"
    }

    $alreadyRunning = Get-NetTCPConnection -LocalPort 8000 -State Listen -ErrorAction SilentlyContinue
    if ($alreadyRunning) {
        Write-Host "Dashboard is already running at $url"
        Start-Process $url
        exit 0
    }

    Write-Host "Starting the collector and the web API..."

    Start-Process -FilePath 'powershell.exe' -WorkingDirectory $root -ArgumentList @(
        '-NoExit', '-NoProfile', '-Command',
        "& '$python' -m nmd.collector"
    )

    Start-Process -FilePath 'powershell.exe' -WorkingDirectory $root -ArgumentList @(
        '-NoExit', '-NoProfile', '-Command',
        "& '$python' -m uvicorn nmd.api:create_app --factory --host 127.0.0.1 --port 8000"
    )

    # Wait until the API answers (max ~15 seconds).
    for ($i = 0; $i -lt 30; $i++) {
        try {
            Invoke-WebRequest -Uri $url -UseBasicParsing -TimeoutSec 1 | Out-Null
            break
        } catch {
            Start-Sleep -Milliseconds 500
        }
    }

    Start-Process $url
    Write-Host "Dashboard opened at $url"
    Write-Host "Close the two 'NMD' windows to stop the services."
} catch {
    Write-Host ""
    Write-Host "ERROR: $($_.Exception.Message)" -ForegroundColor Red
    Read-Host "Press Enter to close"
    exit 1
}
