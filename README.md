# Lyra V9.1 — Native Rust GPUI Studio & Unified Hybrid Audio Pipeline

![Lyra V9.1 Studio — Live 6-Stem Decode, Bar Chord Ruler & Pro-DAW Arrangement](docs/assets/lyra-v9.1-studio.jpg)

> **Lyra V9.1** is a **native Rust GPUI 0.3 Pro-DAW Studio** wired directly to a unified, OPSEC-hardened hybrid audio pipeline: **6-Stem Decode & Audio-to-MIDI**, **Live In-App Reconstruction Lab** (`0.5× Half-Speed`, live pass soloing, bar-by-bar chord ruler), **Stem-Aware Song Dissection**, **Lyra's Soul V9 (strict audio-token-only AI composer gate)**, **Lyria 4 (`v1beta/interactions` API + 0-CU Blueprint)**, **Stable Audio 3.0 Medium (Colab) & Large (API)**, **ACE-Step 1.5 XL (Colab)**, **Audio DNA & 6-Axis Fail-Closed Verifier**, and **REAPER VST3 Stem Rendering**.

*(The legacy Lyra V7 milestone is preserved on git tag `lyra-v7-archive`.)*

---

## Architecture & 10-Step Audio Pipeline

| Stage | Module | What It Does |
| :--- | :--- | :--- |
| **1. Universal Audio Ingest** | `reference_dna.py`, `decode_engine_v8.py` | Decodes 12 audio formats (`wav, mp3, flac, ogg, opus, m4a, aac, wma, aiff, aif, webm, mp4`) to 48 kHz stereo float32 with non-destructive leading-silence & loudness metadata. |
| **2. 6-Stem Separation (`Decode`)** | `split_worker.py`, `stem_cleaner.py` | Splits into cleaned `Vocals`, `Guitar`, `Bass`, `Drums`, `Piano`, `Other` WAVs via SHA-256-verified `htdemucs_6s` (6-thread CPU cap) with clean `Mix only` fallback when weights are absent. |
| **3. Per-Stem Audio → MIDI & DNA** | `decode_engine_v8.py` | Transcribes isolated stems (`pyin` Bass/Vocals, 3-band GM Drums, CQT / opt-in `basic-pitch` Guitar/Piano/Other), writes portable SMF Type-1 `Reconstruction.mid`, guitar string/fret estimates, and **Sound Signature DNA** (`decoded_notes.json`). |
| **4. Live In-App Reconstruction Lab** | `crates/lyra-ui/`, `crates/lyra-audio/` | Loads all 6 stems straight into the native Rust arrangement lanes with M/S/dB faders, waveforms, bar-by-bar chord ruler, Sound Signature tags, 1-click Live Pass soloing (`Low + Attacks`, `Accompaniment`, `Vocals`, `All Stems`), and real-time WASAPI **`0.5× Half-Speed`**. |
| **5. Stem-Aware Deep Dissector** | `song_dissector_v8.py` | 6-layer dissection (SSM sections, 5-band Role Activity Matrix, micro-groove template, harmonic tension arc, `<140 Hz` spatial map, hook recurrence) upgraded to use real isolated stems + decoded MIDI. |
| **6. Lyra's Soul V9 + Audio-Native AI** | `soul_composer_v8.py`, `lyras_soul.py`, `astra_director.py` | Re-wires Lyra's Peak-Producer Soul into V9 with a **strict audio-token-only gate (`AudioTokensRequiredError`)** — rejects text-only LLMs and empty audio clips. Supports `Offline V8 (0 CU)`, `Astra Audio Soul`, and `Gemini Audio Soul` with bounded 2-round self-repair. |
| **7. Groove-Transfer & Acoustic Physics** | `articulation_physics_v8.py` | Locks note timing to decoded micro-groove (single `timing_owner` invariant), adds strum-spread, rasgueo, bass grace notes, CC11 breath arcs, and subtle acoustic `slap_rattle` downbeat accents. |
| **8. Instant Local Preview** | `acoustic_preview_synth_v8.py` | 48 kHz stereo offline preview WAVs (`0 CU`) auditioned directly via native Rust **WASAPI**. |
| **9. Pluggable Generative Instrument Renderer** | `lyria_4_client.py`, `stable_audio_3_client.py`, `colab_ace_client.py` | **Lyria 4 · API (\$0.10)** (pinned `v1beta/interactions`, 300s timeout, 48 kHz WAV, `previous_interaction_id` branching, auto instrumental-only bed + 0-CU `Lyria 4 Blueprint`), **Stable Audio 3.0 Medium (Colab)**, **Stable Audio 3.0 Large (API)**, and **ACE-Step 1.5 XL (Colab)** — all behind strict **2-step approval (`Review Job` → `Confirm & Send`)**. |
| **10. Fail-Closed Verifier, REAPER & Taste Ledger** | `hit_verifier_v8.py`, `score_engine.py`, `taste_ledger.py` | 6-axis verifier (`<= -1.0 dBTP`, `<140 Hz` mono `>= 0.90`, cleanroom SHA-256), atomic `Approve Hook` → `Render REAPER Stems` (`Lyra.rpp`) + `Open in REAPER`, and closed-loop local `exports/taste_ledger.jsonl`. |

---

## Quickstart (Clone & Wire Your Own Credentials)

### Prerequisites
- **Windows 10/11** with **Rust** (`https://rustup.rs/`) and **Python 3.11+** (`https://www.python.org/`)
- **FFmpeg** on `PATH` (for MP3/FLAC/M4A/OGG/OPUS decoding)
- **REAPER** *(optional — only needed for `Render REAPER Stems` / `Open in REAPER`)*

### 1. Clone & Bootstrap (Zero-Secret Setup)
```powershell
git clone https://github.com/kiraduwang/lyra.git
cd lyra
.\scripts\setup-lyra.ps1
```
`setup-lyra.ps1` creates your private `.env` from `.env.example`, locks its Windows ACL to your user account only (`icacls`), installs git pre-push secret-scanning hooks (`gitleaks`), and checks local prerequisites without downloading anything silently.

### 2. Create Local Python DSP Environment
```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install numpy scipy soundfile librosa pytest requests
```
*(Lyra automatically detects `.\.venv\Scripts\python.exe`, or you can point `LYRA_PYTHON` in `.env` to an existing virtualenv.)*

### 3. Configure Your Own Credentials in `.env` *(Never Committed)*
Open `.env` and fill in only the optional engines you want to use (leave unused `<your-...>` placeholders intact):

| Key | Purpose |
| :--- | :--- |
| `LYRA_PYTHON` | Path to your Python venv `python.exe` (auto-detected if `.venv` exists) |
| `LYRA_MODELS` | Optional directory containing verified `htdemucs_6s.yaml` + weights for 6-stem `Decode` |
| `LYRA_STABLE_AUDIO_URL` | HTTPS tunnel URL from running [`colab/lyra_v9_stable_audio_3_colab.ipynb`](colab/lyra_v9_stable_audio_3_colab.ipynb) on your own Colab L4/A100 |
| `LYRA_STABLE_AUDIO_TOKEN` | Bearer token you set in Colab Secrets for Stable Audio 3 Medium |
| `STABILITY_API_KEY` | Optional Stability AI API key (`platform.stability.ai`) for **Stable Audio 3.0 Large** |
| `GEMINI_API_KEY` | Optional Gemini API key for **Gemini Audio Soul** (audio-native models only) |
| `LYRA_ACE_URL` / `LYRA_ACE_TOKEN` | Optional Google Colab ACE-Step 1.5 XL HTTPS endpoint + Bearer token |
| `LYRA_REAPER_EXE` | Optional path to `reaper.exe` if installed outside `Program Files` |

*(For **Astra Audio Soul**, set your OpenAI credentials via your OS environment or Windows Credential Manager — never commit keys to git.)*

### 4. Build & Launch the Native Rust Studio
```powershell
cargo run -p lyra-ui
```

---

## Using Stable Audio 3.0 Medium on Google Colab
1. Open [`colab/lyra_v9_stable_audio_3_colab.ipynb`](colab/lyra_v9_stable_audio_3_colab.ipynb) in Google Colab on an **L4 or A100** runtime.
2. Add only **`HF_TOKEN`** (free Read token with access to `stabilityai/stable-audio-3-medium`) in Colab Secrets — **no ngrok account needed** (uses a zero-account Cloudflare Quick Tunnel and auto-generates a random `LYRA_STABLE_AUDIO_TOKEN`).
3. Run all cells, paste the two printed `LYRA_STABLE_AUDIO_URL` / `LYRA_STABLE_AUDIO_TOKEN` lines into your local `.env`, and click **`Check Stable Audio`** (`0 CU`) in `lyra.exe`.
4. Stop the Colab runtime when finished so you don't accrue idle GPU charges.

---

## OPSEC & Security Hardening
- **Zero secrets in git:** `.env` is gitignored, ACL-locked to the current user by `setup-lyra.ps1`, and guarded by `gitleaks` pre-push hooks (`scripts/pre-push-audit.ps1`).
- **Strict `.env` allowlist:** `v8_bridge::parse_local_dotenv` forwards only allowlisted keys to child processes (blocking `PATH`/`LD_PRELOAD` injection) and ignores `<your-...>` placeholders.
- **HTTPS-only & no cross-host redirects:** Remote Colab/API clients reject insecure remote `http://` URLs and disable automatic redirects (`allow_redirects=False`).
- **Strict audio-token-only AI gate:** `soul_composer_v8.py` raises `AudioTokensRequiredError` if any text-only model or empty audio clip is passed to an AI composer.
- **2-step spend gate & atomic hook approval:** Zero remote compute or API credits are spent until you click `Review Job` → `Confirm & Send`, and REAPER stem rendering stays locked until `Approve Hook`.

---

## Offline Verification (`0 CU`, `$0` Spend)
```powershell
cargo test --workspace --locked --offline
cargo build -p lyra-ui --locked --offline
& $env:LYRA_PYTHON -m pytest workers/stem-separator/ -q
.\scripts\pre-push-audit.ps1
```

See [docs/lyra_v8.md](docs/lyra_v8.md) for deeper module architecture notes.
