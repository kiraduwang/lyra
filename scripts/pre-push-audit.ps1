$ErrorActionPreference = 'Stop'
Write-Output '=== Lyra Pre-Push Security Audit ==='
git status --short
Write-Output '--- Staged diff summary ---'
git diff --cached --stat

$gitleaks = Get-Command gitleaks -ErrorAction SilentlyContinue
if (-not $gitleaks) {
  $candidate = Join-Path $env:USERPROFILE '.local\bin\gitleaks.exe'
  if (Test-Path $candidate) { $gitleaks = $candidate }
  else { throw 'gitleaks binary not found!' }
} else {
  $gitleaks = $gitleaks.Source
}

Write-Output '--- Running gitleaks working-tree scan ---'
& $gitleaks dir . --redact --verbose --config .gitleaks.toml
if ($LASTEXITCODE -ne 0) {
  throw 'GITLEAKS DETECTED SENSITIVE DATA IN WORKING TREE! Push aborted.'
}

Write-Output '--- Running gitleaks git history scan ---'
& $gitleaks git . --redact --verbose --config .gitleaks.toml
if ($LASTEXITCODE -ne 0) {
  throw 'GITLEAKS DETECTED SENSITIVE DATA IN GIT HISTORY! Push aborted.'
}
Write-Output '=== AUDIT PASSED: Clean to push ==='
