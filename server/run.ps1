$ErrorActionPreference = "Stop"
Set-Location (Split-Path $PSScriptRoot)
$port = if ($env:BRIDGE_PORT) { $env:BRIDGE_PORT } else { 8765 }
if (Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue) { throw "porta $port já em uso" }
python server/bridge_server.py
