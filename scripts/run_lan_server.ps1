# Runs the Gomrok LAN API server and restarts it if it stops.
# Used by the Windows scheduled task "Gomrok API Server" at computer startup.
$ErrorActionPreference = 'Continue'
$root = Split-Path -Parent $PSScriptRoot
$backend = Join-Path $root 'backend'
$logDir = Join-Path $backend 'var\server-logs'
New-Item -ItemType Directory -Force -Path $logDir | Out-Null
$logFile = Join-Path $logDir 'server.log'
$uvicorn = Join-Path $backend '.venv\Scripts\uvicorn.exe'

Set-Location $backend
$env:ENVIRONMENT = 'development'
$env:DATABASE_URL = 'sqlite:///./dev_gomrok.sqlite3'
$env:UPLOAD_DIR = './var/documents'
$env:JWT_SECRET_KEY = 'DEV_ONLY_SECRET_KEY_CHANGE_BEFORE_DEPLOYMENT_123456'
$env:BOOTSTRAP_ADMIN_USERNAME = 'admin'
$env:BOOTSTRAP_ADMIN_PASSWORD = 'admin'
# null = origin of the Windows desktop app (file://) when it talks to this server.
$env:CORS_ORIGINS = 'https://localhost,http://localhost,capacitor://localhost,http://localhost:5173,null'

while ($true) {
    # Keep the log from growing without limit.
    if ((Test-Path $logFile) -and ((Get-Item $logFile).Length -gt 10MB)) {
        Move-Item -Force $logFile (Join-Path $logDir 'server.old.log')
    }
    "[$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')] Starting Gomrok API on 0.0.0.0:8000" | Add-Content -Path $logFile -Encoding utf8
    & $uvicorn app.main:app --host 0.0.0.0 --port 8000 *>> $logFile
    "[$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')] Server stopped (exit $LASTEXITCODE); restarting in 5 seconds" | Add-Content -Path $logFile -Encoding utf8
    Start-Sleep -Seconds 5
}
