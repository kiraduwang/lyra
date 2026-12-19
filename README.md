# Lyra V8 — Native Rust GPUI Studio & Unified Hybrid Audio Pipeline

> **Branch `lyrav8`** evolves Lyra into a **native Rust GPUI 0.3 Pro-DAW Studio** wired directly to the unified offline **Lyra V8 Dissector, Physical-Modeling Acoustic Preview Synth, Astra Recomposer, 6-Axis Fail-Closed Hit Verifier**, live **Google Colab ACE-Step 1.5 XL** (with 2-step approval), and integrated **REAPER VST3 stem rendering**. (`main` preserves Lyra V7 untouched.)

## Core Capabilities
- **Native Rust Pro-DAW Studio (`crates/lyra-ui/`, `crates/lyra-backend/src/v8_bridge.rs`):** 2-tab Studio / Mix & Export layout, universal 12-format audio import (`wav, mp3, flac, ogg, opus, m4a, aac, wma, aiff, aif, webm, mp4`), zero presets, live 6-axis verifier meters, direct **WASAPI** auditioning, and atomic human hook approval.
- **Live Google Colab ACE-Step 1.5 XL Integration:** Built-in `Check Colab` health check (`0 CU`) and explicit 2-step `Review ACE` → `Confirm & Send to Colab` dispatch using your own `LYRA_ACE_URL` and `LYRA_ACE_TOKEN` from `.env`.
- **Integrated REAPER Stem Rendering:** After approving a hook (`Approve Hook`), render real VST3 stems + editable `Lyra.rpp` with `Render REAPER Stems` and open directly with `Open in REAPER`.
- **6-Layer Deep Song Dissector & Acoustic Preview Synth (`0 CU` Local CPU):** Bar-level SSM segmentation, 5-band Role Activity Matrix, micro-groove physics, instant 48 kHz Karplus-Strong/tololoche/formant preview WAVs, and fail-closed verification (`<= -1.0 dBTP`, `<140 Hz` correlation `>= 0.90`, cleanroom SHA-256 check).

## Quickstart (Clone & Wire Your Own Credentials)

```powershell
git clone -b lyrav8 https://github.com/kiraduwang/lyra.git
cd lyra
.\scripts\setup-lyra.ps1
```

1. **Create the local Python DSP virtualenv:**
   ```powershell
   python -m venv .venv
   .\.venv\Scripts\python.exe -m pip install numpy scipy soundfile librosa pytest
   ```
   *(Lyra automatically detects `.\.venv\Scripts\python.exe`, or you can set `LYRA_PYTHON` in `.env`.)*

2. **Wire your own credentials in `.env` (never committed):**
   - `LYRA_ACE_URL` — HTTPS tunnel URL from your own Google Colab ACE-Step 1.5 XL notebook (`colab/`).
   - `LYRA_ACE_TOKEN` — Bearer token generated in your Colab session.
   - `LYRA_REAPER_EXE` — Optional path to `reaper.exe` if installed outside `Program Files`.

3. **Build & launch the native desktop app:**
   ```powershell
   cargo run -p lyra-ui
   ```

## OPSEC & Hardening Built In
- **Zero secrets in git:** `.env` is gitignored, `setup-lyra.ps1` locks `.env` Windows ACLs to the current user only, and `setup-hooks.ps1` enables `gitleaks` pre-push scanning.
- **Strict `.env` allowlist:** `v8_bridge::parse_local_dotenv` only forwards known `LYRA_*` keys to child processes (blocking `PATH`/`LD_PRELOAD` injection) and ignores `<your-...>` template placeholders.
- **HTTPS-only remote GPU & 2-step CU gate:** Remote Colab URLs refuse insecure `http://` and no GPU compute unit is spent until you explicitly click `Confirm & Send to Colab`.
- **Hook approval gate:** REAPER VST3 stem rendering is blocked until `hook_approved_by_human` is atomically set to `true` in `session_graph.json`.

## Offline Verification (`0 CU`)
```powershell
cargo test --workspace --locked --offline
& $env:LYRA_PYTHON -m pytest workers/stem-separator/ -q
.\scripts\pre-push-audit.ps1
```

See [docs/lyra_v8.md](docs/lyra_v8.md) for the complete architecture map.
