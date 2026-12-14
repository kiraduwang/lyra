param(
    [string]$ZipPath = "$env:USERPROFILE\Downloads\lyra_stems_pack.zip",
    [string]$ExportsRoot = ""
)
$ErrorActionPreference = "Stop"

$RepoRoot = Resolve-Path (Join-Path $PSScriptRoot "..")
if (-not $ExportsRoot) {
    $ExportsRoot = Join-Path $RepoRoot "exports\stems"
}
if (-not (Test-Path -LiteralPath $ZipPath)) {
    throw "Stem pack zip not found at: $ZipPath"
}

$stage = Join-Path $env:TEMP ("lyra-stem-import-" + [DateTimeOffset]::UtcNow.ToUnixTimeSeconds())
New-Item -ItemType Directory -Force -Path $stage | Out-Null
New-Item -ItemType Directory -Force -Path $ExportsRoot | Out-Null

Write-Host "Extracting $ZipPath..."
Expand-Archive -LiteralPath $ZipPath -DestinationPath $stage -Force

$PyExe = Join-Path $env:USERPROFILE "Downloads\ASTRASTUDIO\runtime\splitter-venv\Scripts\python.exe"
$AnchorPy = Join-Path $RepoRoot "workers\stem-separator\reference_anchor.py"

$converted = 0
Get-ChildItem -LiteralPath $stage -Directory | ForEach-Object {
    $songDir = $_
    $destDir = Join-Path $ExportsRoot $songDir.Name
    New-Item -ItemType Directory -Force -Path $destDir | Out-Null

    Get-ChildItem -LiteralPath $songDir.FullName -File | ForEach-Object {
        $f = $_
        if ($f.Extension -ieq ".flac") {
            $outWav = Join-Path $destDir ($f.BaseName + ".wav")
            & ffmpeg -y -v error -i $f.FullName -ar 44100 -ac 2 -c:a pcm_f32le $outWav
            if ($LASTEXITCODE -ne 0) { throw "ffmpeg failed converting $($f.FullName)" }
            $converted++
        } elseif ($f.Extension -ieq ".wav") {
            $outWav = Join-Path $destDir $f.Name
            & ffmpeg -y -v error -i $f.FullName -ar 44100 -ac 2 -c:a pcm_f32le $outWav
            if ($LASTEXITCODE -ne 0) { throw "ffmpeg failed normalizing $($f.FullName)" }
            $converted++
        } else {
            Copy-Item -LiteralPath $f.FullName -Destination (Join-Path $destDir $f.Name) -Force
        }
    }

    if ((Test-Path -LiteralPath $PyExe) -and (Test-Path -LiteralPath $AnchorPy)) {
        Write-Host "Generating reference_blueprint.json for $($songDir.Name)..."
        & $PyExe $AnchorPy $destDir (Join-Path $destDir "reference_blueprint.json") | Out-Null
    }
}

Get-ChildItem -LiteralPath $stage -Filter "catalog.json" -File | ForEach-Object {
    Copy-Item -LiteralPath $_.FullName -Destination (Join-Path $ExportsRoot "catalog.json") -Force
}

Remove-Item -Recurse -Force $stage -ErrorAction SilentlyContinue
Write-Host "Imported $converted stems + reference_blueprint.json anchors into $ExportsRoot cleanly."
