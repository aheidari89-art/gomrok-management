# Runs the Gomrok LAN API server and restarts it if it stops.
# It also restarts the server by itself after any change to backend\app\*.py, so the new code is always active.
# Used by the Windows scheduled task "Gomrok API Server" at computer startup.
$ErrorActionPreference = 'Continue'
$root = Split-Path -Parent $PSScriptRoot
$backend = Join-Path $root 'backend'
$appDir = Join-Path $backend 'app'
$logDir = Join-Path $backend 'var\server-logs'
New-Item -ItemType Directory -Force -Path $logDir | Out-Null
$logFile = Join-Path $logDir 'server.log'
$outLog = Join-Path $logDir 'server.run.out.log'
$errLog = Join-Path $logDir 'server.run.err.log'
$python = Join-Path $backend '.venv\Scripts\python.exe'

Set-Location $backend
$env:ENVIRONMENT = 'development'
$env:DATABASE_URL = 'sqlite:///./dev_gomrok.sqlite3'
$env:UPLOAD_DIR = './var/documents'
$env:JWT_SECRET_KEY = 'DEV_ONLY_SECRET_KEY_CHANGE_BEFORE_DEPLOYMENT_123456'
$env:BOOTSTRAP_ADMIN_USERNAME = 'admin'
$env:BOOTSTRAP_ADMIN_PASSWORD = 'admin'
# null = origin of the Windows desktop app (file://) when it talks to this server.
$env:CORS_ORIGINS = 'https://localhost,http://localhost,capacitor://localhost,http://localhost:5173,null'

function Get-CodeStamp {
    (Get-ChildItem -Path $appDir -Recurse -File -Filter *.py |
        Sort-Object FullName |
        ForEach-Object { "$($_.FullName)|$($_.LastWriteTimeUtc.Ticks)|$($_.Length)" }) -join "`n"
}

function Write-ServerLog([string]$text) {
    Add-Content -Path $logFile -Value "[$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')] $text" -Encoding utf8
}

while ($true) {
    # Keep the log from growing without limit.
    if ((Test-Path $logFile) -and ((Get-Item $logFile).Length -gt 10MB)) {
        Move-Item -Force $logFile (Join-Path $logDir 'server.old.log')
    }
    $stamp = Get-CodeStamp
    Write-ServerLog 'Starting Gomrok API on 0.0.0.0:8000'
    $reason = 'Server exited'
    $delay = 5
    try {
        $proc = Start-Process -FilePath $python -ArgumentList '-m', 'uvicorn', 'app.main:app', '--host', '0.0.0.0', '--port', '8000' `
            -WorkingDirectory $backend -RedirectStandardOutput $outLog -RedirectStandardError $errLog -WindowStyle Hidden -PassThru
        while (-not $proc.HasExited) {
            Start-Sleep -Milliseconds 1500
            if ((Get-CodeStamp) -ne $stamp) {
                $reason = 'Code changed; reloading'
                $delay = 1
                try { Stop-Process -Id $proc.Id -Force -ErrorAction SilentlyContinue } catch { }
                break
            }
        }
        try { $proc.WaitForExit(3000) | Out-Null } catch { }
    } catch {
        $reason = "Could not start the server: $($_.Exception.Message)"
    }
    # Move the server output into the main log before the next run.
    foreach ($file in @($errLog, $outLog)) {
        if (Test-Path $file) {
            try { Get-Content -Path $file -Encoding UTF8 | Add-Content -Path $logFile -Encoding utf8 } catch { }
            Remove-Item -Force $file -ErrorAction SilentlyContinue
        }
    }
    Write-ServerLog "$reason (exit $($proc.ExitCode)); restarting in $delay seconds"
    Start-Sleep -Seconds $delay
}
