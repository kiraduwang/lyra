# Lyra V8 — Native Rust GPUI Studio & Unified Hybrid Audio Pipeline

> **Branch `lyrav8`** evolves Lyra beyond REAPER-coupled CLI scripts into a **native Rust GPUI 0.3 Material Design 3 Studio** wired directly to the unified offline **Lyra V8 Dissector, Physical-Modeling Acoustic Preview Synth, Astra Recomposer & 6-Axis Fail-Closed Hit Verifier**. (`main` preserves Lyra V7 untouched.)

## Core Capabilities (`0 CU` Local CPU)
- **Native Rust Material 3 Studio (`crates/lyra-ui/`, `crates/lyra-backend/src/v8_bridge.rs`):** Dedicated `V8 Studio` tab with M3 dark tonal surfaces (`theme_m3.rs`), 1-click V8 pipeline execution, live 6-axis verifier meters, section macro-dynamic arc bars, direct **WASAPI** auditioning (zero REAPER needed), and atomic human hook approval.
- **6-Layer Deep Song Dissector (`song_dissector_v8.py`):** Bar-level SSM + Foote/dynamic novelty segmentation, 5-band Role Activity Matrix, micro-groove template, harmonic tension arc, `<140 Hz` spatial map, and hook recurrence detector.
- **Acoustic Articulation Physics (`articulation_physics_v8.py`):** Correlated ensemble pulse curves, role pocket offsets, 6/12-string strum-spread & choked *rasgueo* physics, *tololoche* approach grace notes, CC11 breath arcs, and `<140 Hz` mono acoustic glue.
- **Offline Physical-Modeling Preview Synth (`acoustic_preview_synth_v8.py`):** Instant 48 kHz stereo preview WAVs (Karplus-Strong steel-string guitar, woody upright bass, formant choir) with zero REAPER dependency.
- **Unified Pipeline & Fail-Closed Verifier (`lyra_v8_pipeline.py`, `hit_verifier_v8.py`, `lyra_v8_studio.py`):** One-call execution, bounded 2-round monotonic self-repair, 4× oversampled true peak (`<= -1.0 dBTP`), `<140 Hz` correlation (`>= 0.90`), and cleanroom SHA-256 enforcement.

## Offline Verification (`0 CU`)
```powershell
cargo test --workspace --locked --offline
& $env:LYRA_PYTHON -m pytest workers/stem-separator/ -q
.\scripts\pre-push-audit.ps1
```

See [docs/lyra_v8.md](docs/lyra_v8.md) for the complete architecture map.
