> Historical reference only. LYRAV5 supersedes these instructions. Follow AGENTS.md and RESUME.md for active production.

# Lyra — Final Master Specification

Build **Lyra**, a sleek, Apple Music / iOS Liquid Glass, GPU-accelerated **Rust + GPUI** Windows desktop **Executive Producer Studio** engineered to turn raw musical taste into studio-grade tracks with **effortless simplicity, studio-grade style, and minimum RAM/CPU/iGPU overhead**.

Target hardware: **Windows 11, Ryzen 7 7800X3D (8C/16T, AVX-512, 2-CU Radeon iGPU), 32 GB DDR5 RAM** (no dedicated GPU yet), paired with **REAPER 7.86** via pinned **`twelvetake-reaper-mcp@1.13.0`** (`stdio`), **OpenAI `gpt-6.3-astra`** (Responses API) as the audio-capable composer/executive producer, and an optional **Google Cloud Run NVIDIA L4 GPU** burst backend.

## Role Split & Repo Isolation
- **App Creation & Testing (Antigravity):** Writes all code, builds, and runs all tests. May query local `codex-cli` (`gpt-6.3-astra`) sparingly for short second-opinion reviews/ideas only (never bulk code generation).
- **Music & Media (`gpt-6.3-astra` inside Lyra):** Acts as the composer & executive producer—owns all musical decisions, arrangements, MIDI writing, audio listening/judging, and actual media/MIDI/audio files.
- **Portable Clean Repo:** Clean, zero-hardcoded-path Git repository (`lyra/` → private GitHub repo `kiraduwang/lyra`), isolated from song media folders.

## 0. Security, Verification & GitHub Protection
- 4-Step Download Gate: verified official URL + pinned version, SHA-256 (`Get-FileHash`), Authenticode (`Get-AuthenticodeSignature` where vendor-signed), and Windows Defender scan (`MpCmdRun.exe`). Committed `Cargo.lock` + `cargo audit`.
- Zero Secrets: OpenAI API key strictly in Windows Credential Manager (`keyring` + `secrecy::SecretString`). GCP strictly via local `gcloud` OAuth / `gcloud run services proxy` bound to `127.0.0.1` (zero service-account JSON keys).
- Tracked `.githooks/pre-commit` + `.gitleaks.toml` (blocks secrets AND personal user-profile paths) + `scripts/pre-push-audit.ps1`.
- Local Isolation: `127.0.0.1` only; `twelvetake-reaper-mcp` over `stdio`.

## 1. Minimal RAM, iGPU-Safe Rendering & Real-Time Audio Safety
- Idle target < 150–250 MB RAM, ~0% idle CPU/iGPU; adaptive 0/60/120fps; pause animations when unfocused/minimized.
- Single-active-model residency, `mmap` GGUF, 90s idle worker eviction TTL, 6-thread cap (`physical_cores - 2`) at `BELOW_NORMAL_PRIORITY_CLASS`.
- Disk-streamed audio via lock-free ring buffers, BLAKE3 `.peaks` cache, WASAPI Shared Mode + optional REAPER-as-Audio-Engine toggle, atomic SQLite WAL snapshots.

## 2. Apple Music / iOS Liquid Glass 3-Mode GPUI Interface
- Native Windows 11 Mica/Acrylic backdrop + pre-blurred dynamic ambient mesh + floating Liquid Glass pills with 1px top specular rims.
- Slim 48px floating top bar (`Create` · `Mix` · `Export`, Play/Pause, Loop, `BPM · Key`, `Before/After`, `Undo`, `Local`/`Cloud L4` status dot).
- Center Stage shows ONLY the active mode: `Create` (art, waveforms, Living Song Cards, A/B/C pills, floating bar-selection capsule, slide-over Piano Roll/ABC), `Mix` (2D-shaded Liquid Glass Neon Vinyls + Ghost Air + 4-pad Performance Pill + Reference A/B), `Export` (single frosted-glass mastering card).
- Floating Bottom Producer Pill (`gpt-6.3-astra` + 4 smart chips + Hum-to-Hook + Let Astra Listen) + hidden `Studio Details` sheet (`Ctrl+.`).

## 3. Pluggable Generation Engine (`GenerationBackend` Trait)
- ACE Music V1 Flash (full vocal/lyric songs, ABC score-first, covers) & Stable Audio 3 (SFX, risers, beds, surgical bar-range inpainting/continuation).
- Modes: `Local CPU/RAM (audio.cpp GGUF)` (30.72s `Q4_0` hook-first → `Q8_0` final), `Google Cloud Run L4 GPU` (Service with `--min-instances=0 --max-instances=1 --no-gpu-zonal-redundancy --use-http2` + Cloud Run Job for LoRA + private regional GCS FUSE weights + `~$1.05-$1.10/hr` honest tracking & hard client cutoff), `Local GPU Auto`.

## 4. End-to-End MIDI, REAPER Sync, Stems, Genre Brain & `gpt-6.3-astra`
- `lyra-midi`: SMF 0/1 (`midly`), hardware MIDI (`midir`), scale-locked QWERTY keyboard, ABC↔MIDI, groove humanize.
- `lyra-reaper`: `twelvetake-reaper-mcp@1.13.0` (`stdio`), atomic REAPER Undo blocks, click-free A/B/C take-lanes.
- `lyra-audio`: sample-aligned `f64` Ghost Air (`Original - Sum(Stems)`), `ebur128` LUFS + 4x true-peak limiter, WAV/MP3/Stems/MIDI export.
- `lyra-brain`: streaming native Rust Genre Brain (`brain.json`) + dual-brain blend.
- `lyra-astra`: Responses API, canonical sorted-key JSON (`BTreeMap`) prompt caching, ~12 high-level musical macro tools, 12–16s surgical audio listening, and personal `taste.json` memory.
