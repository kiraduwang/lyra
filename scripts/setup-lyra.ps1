#requires -Version 5.1
<#
.SYNOPSIS
    Turnkey local bootstrap for Lyra V8 (zero secrets, OPSEC-hardened).
.DESCRIPTION
    1. Creates a private `.env` from `.env.example` (if missing) and restricts its
       Windows ACL to the current user only.
    2. Installs local git pre-push OPSEC hooks (`setup-hooks.ps1`).
    3. Audits local tool availability (`cargo`, `python`, `ffmpeg`, optional `reaper.exe`)
       without downloading or installing anything silently.
#>
[CmdletBinding()]
param()

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
Set-Location $repoRoot

Write-Host "`n=== Lyra V8 Local Setup (Zero-Secret Bootstrap) ===" -ForegroundColor Cyan

# 1. Create private .env from .env.example if missing
$envExample = Join-Path $repoRoot '.env.example'
$envFile    = Join-Path $repoRoot '.env'
if (-not (Test-Path $envFile)) {
    Copy-Item -Path $envExample -Destination $envFile
    # Harden ACL: restrict .env to current user (read/write) only
    icacls $envFile /inheritance:r /grant:r "$($env:USERNAME):(R,W)" | Out-Null
    Write-Host "[OK] Created private .env from .env.example (ACL locked to $env:USERNAME)" -ForegroundColor Green
} else {
    Write-Host "[OK] Local .env already exists (left untouched)" -ForegroundColor Green
}

# 2. Install git pre-push secret-scanning hooks
$hooksScript = Join-Path $PSScriptRoot 'setup-hooks.ps1'
if (Test-Path $hooksScript) {
    & $hooksScript
}

# 3. Check local toolchain (read-only checks; no silent downloads)
function Test-Tool([string]$Name, [string]$InstallHint) {
    $cmd = Get-Command $Name -ErrorAction SilentlyContinue
    if ($cmd) {
        Write-Host "[OK] $Name -> $($cmd.Source)" -ForegroundColor Green
    } else {
        Write-Host "[MISSING] $Name ($InstallHint)" -ForegroundColor Yellow
    }
}

Write-Host "`n--- Local Prerequisites ---" -ForegroundColor Cyan
Test-Tool 'cargo'  'Install Rust from https://rustup.rs/'
Test-Tool 'python' 'Install Python 3.11+ from https://www.python.org/'
Test-Tool 'ffmpeg' 'Optional for MP3/FLAC/M4A/OGG decoding: https://ffmpeg.org/'

$reaperFound = @(
    'C:\Program Files\REAPER (x64)\reaper.exe',
    'C:\Program Files (x86)\REAPER\reaper.exe'
) | Where-Object { Test-Path $_ } | Select-Object -First 1

if ($reaperFound) {
    Write-Host "[OK] REAPER -> $reaperFound" -ForegroundColor Green
} else {
    Write-Host "[OPTIONAL] REAPER not found in Program Files (set LYRA_REAPER_EXE in .env if installed elsewhere)" -ForegroundColor DarkGray
}

Write-Host @"

--- Next Steps (Your Credentials Only) ---
1. Create a local Python venv and install official DSP packages:
     python -m venv .venv
     .\.venv\Scripts\python.exe -m pip install numpy scipy soundfile librosa pytest

2. Open .env and fill in YOUR OWN optional values:
     - LYRA_ACE_URL & LYRA_ACE_TOKEN (from your own Google Colab ACE-Step 1.5 XL notebook)
     - LYRA_REAPER_EXE (only if REAPER is outside Program Files)
     (LYRA_PYTHON is auto-detected from .\.venv\Scripts\python.exe)

3. Verify offline tests & OPSEC audit (0 CU):
     cargo test --workspace --locked
     .\.venv\Scripts\python.exe -m pytest workers/stem-separator/ -q
     .\scripts\pre-push-audit.ps1

4. Build and launch the native Rust desktop studio:
     cargo run -p lyra-ui
"@ -ForegroundColor White
