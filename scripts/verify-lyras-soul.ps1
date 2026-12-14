$ErrorActionPreference = 'Stop'
Write-Output '=== Lyra''s Soul — Zero-Token Local Verification Suite ==='

$py = $null
$candidates = @(
  $env:LYRA_PYTHON,
  (Join-Path $PSScriptRoot '..\workers\stem-separator\.venv\Scripts\python.exe'),
  (Join-Path $env:USERPROFILE 'Downloads\ASTRASTUDIO\runtime\splitter-venv\Scripts\python.exe')
)
foreach ($cand in $candidates) {
  if ($cand -and (Test-Path $cand)) { $py = $cand; break }
}
if (-not $py) { $py = 'python' }

Write-Output '--- 1/3: Python Unit & Lyra''s Soul Regression Tests ---'
if (-not (Get-Command cargo -ErrorAction SilentlyContinue)) { throw 'Cargo is required for verification.' }
& $py -m pytest workers/stem-separator/
if ($LASTEXITCODE -ne 0) { throw 'Pytest suite failed!' }

Write-Output '--- 2/3: Rust Workspace Tests ---'
cargo test --workspace
if ($LASTEXITCODE -ne 0) { throw 'Cargo tests failed!' }

Write-Output '--- 3/3: Pre-Push Secret & Hygiene Audit ---'
& (Join-Path $PSScriptRoot 'pre-push-audit.ps1')
if ($LASTEXITCODE -ne 0) { throw 'Pre-push audit failed!' }

Write-Output '=== ALL GATES GREEN: Safe to git commit & push, or run 1 song with Astra ==='
