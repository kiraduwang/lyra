> Historical reference only. LYRAV5 supersedes these instructions. Follow AGENTS.md and RESUME.md for active production.

# Antigravity Handoff — Lyra Setup B (Lyra's Soul + Colab L4 ACE-Step 1.5 `lego` + Live REAPER MCP)

> **Token Discipline Rule:** All core **Lyra's Soul** code, tests, and the Colab ACE-Step 1.5 REST client are ALREADY written in this ZIP. Do NOT rewrite existing working files from scratch, do NOT burn tokens editing Rust/GPUI, and do NOT spend Astra calls until the 8-bar Setup B verification passes and I give **GO**.

## Mission
Move Lyra off blind 30-minute CPU `text2music` renders and into **Setup B (Sample-First + Audio-Conditioned `lego` Backing + Live REAPER Control Plane)** so we produce **1 undeniable hit song today** (`CORONA IRAE V2` or `louis_guiabern`-paced track fusing `dies_irae:Vocals` + `blooming_villain:Guitar` / `vino_tinto`).

## Raw Material to Inspect First (No Summaries)
1. `RESUME.md`, `decisions.md`, `AGENTS.md`
2. `workers/stem-separator/lyras_soul.json` and `workers/stem-separator/lyras_soul.py`
3. `workers/stem-separator/colab_ace_client.py` and `workers/stem-separator/test_colab_ace_client.py`
4. `scripts/lyra_hybrid_daw.py` and `scripts/verify-lyras-soul.ps1`
5. `notebooks/lyra_ace_step_15_colab_l4.ipynb`
6. Our actual raw ripped stems on disk (`louis_guiabern`, `dies_irae`, `blooming_villain`, `vino_tinto`)

## Step-by-Step Execution Plan

### Step 1: Run Existing Zero-Token Gates First
- Run `.\scripts\verify-lyras-soul.ps1` (runs `pytest workers/stem-separator/`, `cargo test --workspace`, and `pre-push-audit.ps1`).
- Confirm all unit tests pass (including `test_lyras_soul.py`, `test_hit_critic.py`, and `test_colab_ace_client.py`) and `gitleaks` reports `0` leaks.
- Do NOT touch `exports/session-1797268595217816400` and do NOT reapply `in-flight.patch`.

### Step 2: Wire `colab_ace_client.py` Into `scripts/lyra_hybrid_daw.py` (`--ace-backend colab-lego`)
- Add `--ace-backend {local-cpu,colab-lego,colab-cover}` (default `local-cpu` for backward compatibility, `colab-lego` for Setup B) and `--ace-url` (falls back to `$env:LYRA_ACE_URL`).
- When `--ace-backend colab-lego` is selected:
  1. **Invert the pipeline (Sample-First):** Build the dry chopped/beat-locked ripped-stem skeleton FIRST (e.g., `dies_irae:Vocals` + `blooming_villain:Guitar` / `vino_tinto` locked to `louis_guiabern`'s bar grid) and write `work_dir/ripped_skeleton.wav`.
  2. Call `colab_ace_client.generate_lego_stem()` against the Colab L4 `ACE-Step 1.5` Base/XL-Base server to generate **audio-conditioned `drums` and `bass`** (and optionally `strings`/`brass`) that literally listen to `ripped_skeleton.wav` instead of blind `text2music`.
  3. Feed the resulting stems + `ripped_skeleton` stems into **Lyra's Soul** (`build_soul_dossier` -> Astra Call 2 audio-token editing -> `verify_soul_composition`) and render clean final stems + `Lyra.rpp`.
- Keep all credentials/URLs strictly in env vars (`LYRA_ACE_URL`), never hardcoded.

### Step 3: Verify Live REAPER Control Plane (`twelvetake-reaper-mcp`)
- Check if `twelvetake-reaper-mcp` bridge (`reaper_mcp_bridge.lua`) is already installed in `%APPDATA%\REAPER\Scripts\`.
- **Ask my explicit approval before running any `uvx` / `pip` install or downloading any external file.**
- If installed and REAPER is open, verify we can open the generated `Lyra.rpp` live so Astra can inspect/tweak levels, EQ, and real VST3 plugins directly in REAPER without hand-packing binary chunks.

### Step 4: Prototype Experiment-Settleable Choices on an 8-Bar Drop Before Full Song
- On ONE 8-bar Chorus drop (fusing `dies_irae:Vocals` + `blooming_villain:Guitar` locked to `louis_guiabern`), run a timed A/B comparison:
  - **Prototype A:** `ACE-Step 1.5` `lego` (`drums` + `bass` conditioned on `ripped_skeleton.wav` via Colab L4) + dry ripped stems.
  - **Prototype B:** `ACE-Step 1.5` `cover` (`audio_cover_strength=0.75`) on `ripped_skeleton.wav`.
- Measure both with external gates: onset-to-downbeat alignment (`< 20 ms`), `<140 Hz` mono phase (`>= 0.90`), strong-beat harmonic clash ratio from `lyras_soul.verify_soul_composition()`, EBU R128 (`-14.0 +/- 0.5 LUFS`, `<= -1.0 dBTP`), and total render wall-clock time.
- Recommend the winner strictly from measured results.

### Step 5: Pause for My GO (Taste & Final Song Run)
- Leave subjective choices to me:
  1. Which 8-bar prototype (`lego` vs. `cover`) sounds more like a real record to my ears.
  2. Which ripped stem balance (`vino_tinto` vs. `blooming_villain` vs. `dies_irae`) I want for the full 75-second song.
  3. Explicit **GO** to commit/push to GitHub and spend Astra's tokens on the full 1-song **Lyra's Soul** Setup B render.
