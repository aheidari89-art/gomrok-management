# Registers the "Gomrok API Server" scheduled task (runs at computer startup as SYSTEM).
# Run from an elevated PowerShell.
$root = Split-Path -Parent $PSScriptRoot
$script = Join-Path $root 'scripts\run_lan_server.ps1'
if (-not (Test-Path $script)) { throw "Script not found: $script" }

$action = New-ScheduledTaskAction -Execute 'powershell.exe' `
  -Argument "-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$script`""

$trigger = New-ScheduledTaskTrigger -AtStartup

$principal = New-ScheduledTaskPrincipal -UserId 'SYSTEM' -LogonType ServiceAccount -RunLevel Highest

$settings = New-ScheduledTaskSettingsSet `
  -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
  -ExecutionTimeLimit ([TimeSpan]::Zero) `
  -MultipleInstances IgnoreNew `
  -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) `
  -StartWhenAvailable

# Stop the old running task first, so the new script is loaded.
Stop-ScheduledTask -TaskName 'Gomrok API Server' -ErrorAction SilentlyContinue
Start-Sleep -Seconds 2

Register-ScheduledTask -TaskName 'Gomrok API Server' -Action $action -Trigger $trigger `
  -Principal $principal -Settings $settings -Force | Out-Null

Start-ScheduledTask -TaskName 'Gomrok API Server'
Get-ScheduledTask -TaskName 'Gomrok API Server' | Select-Object TaskName, State | Format-List
