param(
    [Parameter(Mandatory = $true)]
    [string]$WavPath,
    [string]$Name = "",
    [string]$ExportsRoot = ""
)
$ErrorActionPreference = "Stop"

$RepoRoot = Resolve-Path (Join-Path $PSScriptRoot "..")
if (-not $ExportsRoot) {
    $ExportsRoot = Join-Path $RepoRoot "exports\stems"
}
if (-not (Test-Path -LiteralPath $WavPath)) {
    throw "Vocal WAV not found at: $WavPath"
}

if (-not $Name) {
    $Name = [System.IO.Path]::GetFileNameWithoutExtension($WavPath)
}
$Slug = ($Name.ToLowerInvariant() -replace '[^a-z0-9]+', '_').Trim('_')
if (-not $Slug) {
    throw "Could not derive valid slug from '$Name'"
}

$DestDir = Join-Path $ExportsRoot $Slug
New-Item -ItemType Directory -Force -Path $DestDir | Out-Null
$RawVocals = Join-Path $DestDir "Vocals.wav"

Write-Host "Normalizing '$WavPath' -> '$RawVocals' (44.1 kHz float32 stereo)..."
& ffmpeg -y -v error -i $WavPath -ar 44100 -ac 2 -c:a pcm_f32le $RawVocals
if ($LASTEXITCODE -ne 0) {
    throw "ffmpeg failed normalizing '$WavPath'"
}

$PyExe = Join-Path $env:USERPROFILE "Downloads\ASTRASTUDIO\runtime\splitter-venv\Scripts\python.exe"
if (-not (Test-Path -LiteralPath $PyExe)) {
    $PyExe = "python"
}
$env:PYTHONDONTWRITEBYTECODE = "1"
$env:PYTHONUTF8 = "1"

$CleanerPy = Join-Path $RepoRoot "workers\stem-separator\stem_cleaner.py"
Write-Host "Running studio vocal restoration (stem_cleaner.py)..."
& $PyExe $CleanerPy --slug $Slug --stems-root $ExportsRoot
if ($LASTEXITCODE -ne 0) {
    throw "stem_cleaner.py failed for slug '$Slug'"
}

Write-Host "Analyzing BPM/key & registering '$Slug' in catalog.json..."
& $PyExe -c @"
import json, math
from pathlib import Path
import numpy as np, soundfile as sf, librosa

exports_root = Path(r'$ExportsRoot')
slug = '$Slug'
dest_dir = exports_root / slug
cleaned = dest_dir / 'cleaned' / 'Vocals.wav'
vox_path = cleaned if cleaned.is_file() else (dest_dir / 'Vocals.wav')
data, sr = sf.read(vox_path, dtype='float32', always_2d=True)
mono = data.mean(axis=1)
y22 = librosa.resample(mono[:min(len(mono), sr * 120)], orig_sr=sr, target_sr=22050)
tempo, _ = librosa.beat.beat_track(y=y22, sr=22050)
bpm = round(float(np.asarray(tempo).reshape(-1)[0]), 2)
tuning_cents = round(float(librosa.estimate_tuning(y=y22, sr=22050) * 100.0), 1)
chroma = librosa.feature.chroma_cqt(y=y22, sr=22050).mean(axis=1)
maj_prof = np.array([6.35,2.23,3.48,2.33,4.38,4.09,2.52,5.19,2.39,3.66,2.29,2.88])
min_prof = np.array([6.33,2.68,3.52,5.38,2.60,3.53,2.54,4.75,3.98,2.69,3.34,3.17])
names = ['C','C#','D','Eb','E','F','F#','G','Ab','A','Bb','B']
best_k, best_c = 'C minor', -9.0
for i in range(12):
    cmaj = float(np.corrcoef(chroma, np.roll(maj_prof, i))[0, 1])
    cmin = float(np.corrcoef(chroma, np.roll(min_prof, i))[0, 1])
    if cmaj > best_c: best_c, best_k = cmaj, f'{names[i]} major'
    if cmin > best_c: best_c, best_k = cmin, f'{names[i]} minor'

rms_db = round(20.0 * math.log10(float(np.sqrt(np.mean(mono * mono))) + 1e-12), 2)
wins = []
win_n, step_n = 6 * sr, 4 * sr
for st in range(0, max(1, len(mono) - win_n), step_n):
    w_db = round(20.0 * math.log10(float(np.sqrt(np.mean(mono[st:st + win_n] ** 2))) + 1e-12), 1)
    wins.append({'start_sec': round(st / sr), 'duration_sec': 6.0, 'rms_db': w_db})
wins.sort(key=lambda x: x['rms_db'], reverse=True)
chosen = []
for w in wins:
    if all(abs(w['start_sec'] - c['start_sec']) >= 8 for c in chosen):
        chosen.append(w)
    if len(chosen) >= 3:
        break

meta = {
    'slug': slug,
    'original_file': Path(r'$WavPath').name,
    'duration_secs': round(len(mono) / sr, 2),
    'estimated_key': best_k,
    'estimated_bpm': bpm,
    'tuning_cents': tuning_cents,
    'stem_rms_db': {'Vocals': rms_db},
    'active_categories': ['Vocals'],
    'top_windows_secs': {'Vocals': chosen},
}
(dest_dir / 'meta.json').write_text(json.dumps(meta, indent=2), encoding='utf-8')
cat_path = exports_root / 'catalog.json'
cat = json.loads(cat_path.read_text(encoding='utf-8')) if cat_path.is_file() else []
cat = [e for e in cat if e.get('slug') != slug]
cat.append(meta)
cat_path.write_text(json.dumps(cat, indent=2), encoding='utf-8')
print(json.dumps(meta, indent=2))
"@
if ($LASTEXITCODE -ne 0) {
    throw "Vocal metadata/catalog update failed."
}

Write-Host "Imported & studio-cleaned vocal take '$Slug' -> $DestDir\cleaned\Vocals.wav"
