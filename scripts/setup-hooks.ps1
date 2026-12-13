$ErrorActionPreference = 'Stop'
git config core.hooksPath .githooks
Write-Output 'Configured git core.hooksPath -> .githooks'
