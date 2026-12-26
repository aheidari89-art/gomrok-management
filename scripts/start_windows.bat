@echo off
setlocal
cd /d "%~dp0.."
if not exist .env (
  echo .env not found. Run scripts\install_windows.bat and configure secrets first.
  exit /b 1
)
where docker >nul 2>nul
if errorlevel 1 (
  echo Docker Desktop is required for the PostgreSQL deployment.
  exit /b 1
)
if not exist deployment\certs\fullchain.pem (
  echo TLS certificate is missing: deployment\certs\fullchain.pem
  echo See docs\installation.md. Refusing to start the public HTTPS stack without TLS files.
  exit /b 1
)
if not exist deployment\certs\privkey.pem (
  echo TLS private key is missing: deployment\certs\privkey.pem
  exit /b 1
)
findstr /C:"REPLACE_WITH" .env >nul
if not errorlevel 1 (
  echo .env still contains placeholder secrets. Replace every placeholder before starting.
  exit /b 1
)
findstr /C:"CHANGE_ME" .env >nul
if not errorlevel 1 (
  echo .env still contains CHANGE_ME placeholder values. Replace every placeholder before starting.
  exit /b 1
)
docker compose --env-file .env -f deployment\docker-compose.yml up -d --build
if errorlevel 1 exit /b 1
echo Gomrok Management services started. Open https://localhost (or your configured domain).
