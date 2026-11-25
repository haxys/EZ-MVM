# EZ Music Video Maker installer for Windows.
# Needs nothing pre-installed: it fetches uv, which then downloads Python, FFmpeg and every library.
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
    Write-Host "==> Installing uv (Python package manager)..."
    powershell -NoProfile -ExecutionPolicy ByPass -Command "irm https://astral.sh/uv/install.ps1 | iex"
    $env:Path = "$env:USERPROFILE\.local\bin;$env:Path"
}

Write-Host "==> Installing Python, FFmpeg and EZ-MVM (first run downloads ~300 MB)..."
uv sync --extra gui --no-dev
if ($LASTEXITCODE -ne 0) { throw "uv sync failed" }

Write-Host "==> Checking the install..."
& .\.venv\Scripts\ezmvm.exe doctor

Write-Host ""
Write-Host "All set. Double-click EZ-MVM.cmd to start the app, or use the command line: .\ezmvm.cmd --help"
