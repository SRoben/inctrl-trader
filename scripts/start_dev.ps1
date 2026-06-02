$ErrorActionPreference = "Stop"

$backendRoot = Split-Path -Parent $PSScriptRoot
Set-Location $backendRoot

$venvActivate = Join-Path $backendRoot ".venv\Scripts\Activate.ps1"
if (-not (Test-Path $venvActivate)) {
    Write-Error "Virtual environment not found. Run: python -m venv .venv"
}

. $venvActivate
alembic upgrade head
uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
