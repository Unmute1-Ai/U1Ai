$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

if (-not (Get-Command py -ErrorAction SilentlyContinue)) {
    throw "Python launcher not found. Install Python 3.11+ from https://www.python.org/downloads/windows/ and enable Add Python to PATH."
}

if (-not (Test-Path ".venv\Scripts\python.exe")) {
    py -3.11 -m venv .venv
}

$python = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
& $python -m pip install --upgrade pip
& $python -m pip install -e ".[desktop]"
Write-Host ""
Write-Host "Starting U1 Desktop Agent at http://127.0.0.1:8765"
Write-Host "Keep this PowerShell window open. Press Ctrl+C to stop."
& $python -m u1_desktop_agent
