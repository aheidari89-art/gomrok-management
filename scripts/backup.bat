@echo off
setlocal
cd /d "%~dp0.."
docker compose --env-file .env -f deployment\docker-compose.yml exec backup /usr/local/bin/backup_once.sh
if errorlevel 1 echo Backup failed. Check Docker logs and backup encryption key.
