# Lyra v4 headless pipeline
- Headless v4 pipeline, Lyra's Soul remains v3.0.0. Only Cera Negra V3 is active. No desktop rebuild, paid Cloud Run, Colab submission or remote listening in this pass.
- Offline verification passed 60 pytest tests and 16 Rust workspace tests, with one live Rust test ignored. Gitleaks found zero leaks in the tree and history.
- The Colab gateway retains both HTTP 409 model guards. Cell 3 enables both CPU offloads below 40 GiB and disables both at or above 40 GiB. Syntax and simulated 24/40/80 GiB branches passed locally. Restart on Colab only with authorization.


Read `RESUME.md` and `decisions.md` at the start of every Lyra session, followed by `AGENTS.md` and only the files needed for the job. Before stopping, update both root files in place and commit only those documents unless instructed otherwise. Keep this file under 150 lines. Archive superseded work outside this summary. Do not use `ledger/`.

## Current system architecture (Lyra's Soul v3.0.0)
- **Lyra's Soul (`workers/stem-separator/lyras_soul.json` + `lyras_soul.py`):**
  - Core flow: **Lyra's Soul -> Composes song with soul -> Edits with audio tokens**.
  - Replaces the old 1-sentence hardcoded prompt buzzword with a real role-routed brain (22 master composers/producers + 5 Producer-Video DAW SOPs) plus automatic ingestion of local Markdown treatises (`composer_brain.md`, `composer_treatise.md`, `crates/lyra-composer/src/producer.md`).
  - Extracts beat-synchronous **bar-by-bar harmonic lead sheets** (detected chord, active pitch classes, energy dB, and dominant frequency register) from every active/ripped stem and writes `exports/lyras_soul_dossier.json`.
  - Injects Lyra's Soul, producer-video SOPs, and per-bar stem chord maps directly into Astra Call 1 and Call 2.
  - Runs an **executable pre-render verifier (`verify_soul_composition`)** BEFORE REAPER renders (checking strong-beat chord clashes vs ripped stems, playable ranges, Bach/Mozart contrary motion, humanized dynamics, pre-drop subtraction, and `--ripped-vocals-only`), writing `exports/lyras_soul_verification.json` and auto-running a targeted repair turn (`--max-repair-turns`, default 1) on violations.
- **Clean "Mog Suno" Master-Intact Pipeline (`scripts/lyra_hybrid_daw.py` + `score_engine.py` + `hit_critic.py`):**
  - `_parallel_drum_crush` default `blend=0.0` (opt-in only), `_declick_and_tame_peaks()`, and `overdub_lead_on_intact_master()` (140 Hz HPF on lead, active-window `> -38 dBFS` RMS staging to `-0.5 dB` rel master, zero-phase Mid-only `1.2–2.6 kHz` `-1.8 dB` dynamic pocket, 45ms early reflections on lead only, `<140 Hz` mono `cor_lo >= 0.98`).
  - `--master-intact` (default ON for `--ace-backend colab-text2music` and `colab-cover`) skips `htdemucs_6s` round-tripping on our own GPU master completely, snaps ripped lead entry to measured downbeats (`_detect_downbeat_snap_secs`), and masters via `apply_impact_master_bus()` (`--master-target-lufs -9.5` Impact Master default / `-14.0` Streaming, Side-only `>7 kHz` `+1.2 dB` air, `<= -1.0 dBTP`).
  - Supports `--num-takes`, `--ace-model` (`acestep-v15-xl-sft` / `acestep-v15-xl-turbo`), `--reference-audio`, low-strength `--cover-strength 0.28` on `Bloomi_Guitar`, and dense 30–40 word tag `caption` with section cues in `lyrics`.

## Current session — Cera Negra V3
- Open `exports/cera-negra-v3/Cera Negra V3.RPP` in REAPER. Six items start at zero, 48 kHz stereo, 25.58 s. The 16-bar grid uses 1.53 s per bar (4/4, 156.862745 BPM). Markers use zero-based plan times. The full master plays alone. Mute it before unmuting the five rendered stems, trimmed by 20 dB each because the raw sum peaks at +15.52 dBFS. The stems precede mix and mastering processing.
- The current audition is `exports/cera-negra-v3/Cera Negra V3 - Lyra v4 Master.wav`, printed from the existing mix with the native impact bus. Keep the original WAV and RPP intact. The RPP still references the original master.
- Identical gate windows (0–6.12 s and 18.36 s through the tail) give original → v4 low correlation 0.9943 → 0.9998, loudness -9.54 → -9.52 LUFS, true peak -1.24 → -1.05 dBTP and lift 12.39 → 13.26 dB. New Side/Mid 0.210 → 0.646. Onset error unavailable. User listening decision pending.
- V3 uses the revised Dopamina guitar phrases and Dies Irae choir with overlapping leads. See `revision.json`, `dossier.json`, `checks.json` and `metrics.json`. Reported strong-beat clashes are Guitar vs Choir 0/22 and Choir vs Guitar 1/22 (V2 3/24 each). Both checks pass with a pre-drop warning. The verification score has empty tracks while the render applies gain arcs. V3 master RMS falls from -14.45 to -24.39 dBFS over plan windows 10.5–10.9 and 11.5–11.9.
- Verified REAPER 7.86 and uv/uvx 0.13.15. Installed TwelveTake 1.13.0 Lua bridge and autostart after PyPI SHA-256 comparison, bundled script comparison and Defender scan. Codex already had project-only paths and actions disabled. Read project summary and all six items through MCP. GitHub CLI read access to private origin verified. No push.
- Use the headless Lyra pipeline with Soul v3. Keep Astra Studio retired.
- Existing edits to producer.md and lyra_hybrid_daw.py and untracked scripts/lyra_revision.py remain local.

## Lyra's Soul v3.0.0
- Composer Brain is unified in `workers/stem-separator/lyras_soul.json`, `workers/stem-separator/lyras_soul.py` and `crates/lyra-composer/src/producer.md`.
- Master-intact Best-of-N requests Astra audio-token curation. Existing RMS fallback still applies when Astra is skipped or a pick cannot be obtained. Fractional snapped downbeats survive lead placement. The detector still has a nominal-grid fallback, so confirm real downbeats for the 16-bar trial.
- The harmonic verifier rejects zero coverage when required and checks sustained notes across strong beats. Overdubs preserve a 160 ms wet tail and preserve the original samples outside active and tail windows.
- Repaint uses one-based inclusive bars in 4/4. Master-intact curates only passing prints. The optional REAPER template expects two WAV items named Backing_Master.wav and Lead.wav. No saved production FX template was available for a live render.
