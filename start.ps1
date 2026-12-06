# Starts bridge (8765) and dashboard (8766) in two windows. Ctrl+C in each window stops it.
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
if (-not (Test-Path .env)) { python setup.py pc }
Start-Process powershell -ArgumentList "-NoExit", "-Command", "Set-Location '$PSScriptRoot'; python server/bridge_server.py"
Start-Sleep 2
Start-Process powershell -ArgumentList "-NoExit", "-Command", "Set-Location '$PSScriptRoot'; python dashboard/server.py"
Write-Host "Bridge: http://127.0.0.1:8765/health  |  Painel: abra o link de login mostrado na janela do dashboard"
