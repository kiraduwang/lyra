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
$hasPytest = & $py -c "import importlib.util; print('1' if importlib.util.find_spec('pytest') else '0')"
if ($hasPytest -eq '1') {
  & $py -m pytest workers/stem-separator/
} else {
  & $py -m unittest discover -s workers/stem-separator -p "test_*.py"
}
if ($LASTEXITCODE -ne 0) { throw 'Python tests failed!' }

Write-Output '--- 2/3: Rust Workspace Tests ---'
if (Get-Command cargo -ErrorAction SilentlyContinue) {
  cargo test --workspace
  if ($LASTEXITCODE -ne 0) { throw 'Cargo tests failed!' }
} else {
  Write-Output 'cargo not found in PATH; skipping Rust tests.'
}

Write-Output '--- 3/3: Pre-Push Secret & Hygiene Audit ---'
& (Join-Path $PSScriptRoot 'pre-push-audit.ps1')
if ($LASTEXITCODE -ne 0) { throw 'Pre-push audit failed!' }

Write-Output '=== ALL GATES GREEN: Safe to git commit & push, or run 1 song with Astra ==='
