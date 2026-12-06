$ErrorActionPreference = "Stop"
Set-Location (Split-Path $PSScriptRoot)
if (Get-NetTCPConnection -LocalPort 8766 -State Listen -ErrorAction SilentlyContinue) { throw "porta 8766 já em uso" }
Write-Host "Abra o link de login impresso abaixo. Ctrl+C para parar."
python dashboard/server.py
