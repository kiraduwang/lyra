# Lyra V8 — Unified Hybrid Audio Pipeline & Native Rust GPUI Material 3 Studio

Lyra V8 unifies the entire audio pipeline into one zero-friction engine (`workers/stem-separator/lyra_v8_pipeline.py`) wired directly into the **native Rust GPUI 0.3 desktop app** (`crates/lyra-ui/` + `crates/lyra-backend/src/v8_bridge.rs`) with an offline **Physical-Modeling Acoustic Preview Synth** (`acoustic_preview_synth_v8.py`) and native **WASAPI playback** — eliminating REAPER friction for daily ideation while retaining full REAPER (`sfizz.vst3`) and Colab L4/A100 ACE-Step 1.5 XL handoff once approved.

## Unified Architecture (`0 CU` Local CPU)

```text
Native Rust GPUI App (`crates/lyra-ui` · Material Design 3 `V8 Studio` Tab)
   │  Drop Reference WAV (Analysis Only — Cleanroom)
   ▼
crates/lyra-backend/src/v8_bridge.rs ──► workers/stem-separator/lyra_v8_pipeline.py
   ├── song_dissector_v8.py              6-Layer SongBlueprintV8 (SSM+Foote sections, 5-band activity,
   │                                     micro-groove, harmonic tension, <140 Hz spatial map, hook window)
   ├── genre_fusion_engine.py            Extensible FusionPreset registry
   ├── astra_recomposer_v8.py +          Cleanroom original multi-track score (all 24 major/minor keys,
   │   articulation_physics_v8.py        2/4–7/8 meters, correlated pulse, guitar strum spread, choked
   │                                     rasgueo gates, bass approach notes, CC11 breath phrasing)
   ├── lyra_v8_studio.py                 Bounded 2-round monotonic self-repair + ScoreEngine export
   ├── acoustic_preview_synth_v8.py      Instant 48 kHz stereo preview WAV (Karplus-Strong guitar,
   │                                     woody tololoche bass, formant choir, <140 Hz mono glue)
   └── hit_verifier_v8.py                Fail-Closed 6-Axis Hit Verifier (symbolic + audio + cleanroom)
   │
   ▼
Native WASAPI Audition (`WasapiWavPlayer`) + Atomic `hook_approved_by_human` Gate (`session_graph.json`)
```

## Quick Start (`0 CU`, Native Rust)

```powershell
# 1. Run full Rust + Python offline verification
cargo test --workspace --locked --offline
& $env:LYRA_PYTHON -m pytest workers/stem-separator/ -q
.\scripts\pre-push-audit.ps1

# 2. Launch Native Rust Material 3 Studio App
cargo run -p lyra-ui --offline
```
