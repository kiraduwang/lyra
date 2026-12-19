# Lyra V7 — Headless Hybrid AI Audio Pipeline

Lyra V7 is a meter-aware, genre-agnostic hybrid audio production pipeline built around **Local CPU DSP (`0 CU`)**, **REAPER**, **ACE-Step 1.5 XL** (Colab L4/A100), and **GPT-6.3 Astra** critical-producer routing.

## Core V7 Capabilities
- **Canonical Session Graph (`workers/stem-separator/session_graph.py`):** Atomic `session_graph.json` with exact `3/4`, `6/8`, and `4/4` bar math, a **Single Timing Authority** (`timing_owner`: `raw_audio | performance_transfer | midi_humanize`), `lead_acoustic` raw protection, and an enforced `hook_approved_by_human` gate before Record Finisher.
- **Separated Production DNA & Performance Profile (`reference_dna.py`, `reference_deconstructor.py`):** Separates 6-band spectral tilt, crest, and M/S width from gain- and polarity-invariant band-split onset flux, attack rise time, 80 ms decay contrast, and bass-vs-pick lag.
- **Null-Gated Minimum Separation (`stem_compiler.py`):** PSR-gated GCC-PHAT (`PSR >= 8.0`), Condition C unedited recombination audit (`null <= -24 dB`, `bleed <= -12 dB`), gap-tolerant bounded differential microtiming, and FitzGerald (2010) HPSS.
- **Melody-Free Performance Pattern Library (`performance_library.py`):** Objective multi-role pocket storage in `performance_metrics.jsonl` (strictly separated from human selections in `taste_ledger.jsonl`) with circular bar-phase transfer and leave-one-song/player-out validation.
- **Offline Blind Audition Harness (`scripts/lyra_ab_ladder.py`):** Pure-SciPy ITU-R BS.1770 integrated LUFS (`±0.2 LU`) + 4× oversampled true peak (`<= -1.0 dBTP`), pitch-preserving stereo WSOLA (`< 2 cents`), SHA-256 cleanroom reference guard, and unconfounded `A / B / T / C / D / E / F` blind renders.
- **Extensible Genre Fusion & Tiered Colab Routing (`genre_fusion_engine.py`, `colab_gpu_tier.py`, `notebooks/lyra_v7_colab_gpu.ipynb`):** Runtime-extensible `FusionPreset` registry and hardware-aware L4/A100 CU budget guards.

## Repository Map
| Path | Role |
| :--- | :--- |
| `scripts/lyra_hybrid_daw.py` | Main headless CLI (`--timesig`, `--timing-owner`, `--stage`, `--hook-approved-by-human`, `--performance-branch`) |
| `scripts/lyra_ab_ladder.py` | Offline `0 CU` blind A–F audition & stopping-rule harness |
| `scripts/lyra_v6_tools.py` | Selection CLI (`--reject-all`, `--beats-per-bar`) and local director plan runner |
| `workers/stem-separator/` | Core DSP, SessionGraph, DNA/IR extraction, fusion engine, critic, ledger, and 100+ offline unit tests |
| `notebooks/` | Approval-gated Colab L4/A100 ACE-Step 1.5 XL & LoRA workflows |
| `templates/` | REAPER mastering templates |
| `crates/` | Frozen Rust workspace (do not edit in headless pipeline passes) |
| `exports/` | Ignored local renders, stems, taste ledger, and performance metrics |

## Operating Guardrails
- **Local DSP & native mastering by default (`0 CU`, `-1.20 dBTP` target);** REAPER mastering chain remains experimental.
- **Explicit human approval required** for downloads, installations, remote listening, Colab L4/A100 jobs, LoRA training, and Record Finisher (`--hook-approved-by-human`).
- **Cleanroom rule:** Zero reference audio samples mixed into rendered outputs (analysis reference only).
- **OPSEC:** Never commit secrets, credentials, generated media, or personal machine paths (`scripts/pre-push-audit.ps1` must report `0` leaks).

## Offline Verification (`0 CU`)
With `$env:LYRA_PYTHON` pointing to the existing splitter venv executable:

```powershell
# Run full Python offline test suite
& $env:LYRA_PYTHON -m pytest workers/stem-separator/ -q

# Run pre-push OPSEC & secret scan
.\scripts\pre-push-audit.ps1
```
