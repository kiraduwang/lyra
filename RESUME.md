# Lyra & Astra Resume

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
  - **Verified Offline Gates (`0` Astra tokens):** `53/53` Python tests (`test_score_engine.py` + `test_lyras_soul.py` + `test_colab_ace_client.py` + `test_hit_critic.py`), `16 passed` Rust workspace tests (`1` ignored live test), `gitleaks` `0` leaks.

## Prior reference — REX MUNDI
- Prior A/B reference — **`REX MUNDI`** (`D minor`, `136 BPM`, `60.0s`, 11 tracks, `Lyra.rpp`, A/B linked to `session-1797265034290167300`), `100.0/100` Hit-DNA, `-13.6 LUFS`, `-1.33 dBTP`.

## Prior Session — IRON SOVEREIGN (Score-First -> Colab L4 Mode B+C Live Re-Performance)
- **Historical session:** `session-1797279295900809200` — **`IRON SOVEREIGN`** (`152 BPM`, `88.42s` / `56 bars`, `D minor` composed, strictly instrumental, `Lyra.rpp`).
- **Architecture (`scripts/lyra_score_first_reperform.py`, strictly 2 Astra calls):**
  - **Stage 1 (Astra Call 1 + Lyra's Soul):** Composed full 56-bar 7-section orchestral-rock song from scratch (`drums_full`, `bass`, `timpani`, `cello_spic`, `strings`, `brass`, `piano` + `Bloomi_Guitar`, `0` strong-beat clashes) anchored to `You Face Louis Guiabern` emotional arc.
  - **Stage 2 (Colab L4 `hybrid-bc` async `/lyra_submit` + `/lyra_poll`):** Mode B `cover 0.78` (live studio Guitar + room) + Mode C Chained Iterative `lego` (`Drums`, `Bass`, `Strings`, `Brass`, ~166s each, zero timeouts).
  - **Stage 3 (Astra Call 2 Audio-Token Final Mix):** Direct audio-token listening & studio mix through `_declick_and_tame_peaks` + `<140 Hz` mono lock + 2-pass EBU R128.
  - **Audio Metrics:** `-13.91 LUFS`, `-1.10 dBTP`, Crest `15.46 dB` (zero needle spikes), Master `<140 Hz` phase `0.992`, Hit-DNA `86.01/100` (~93/100 excluding instrumental `vocals_stem_unavailable`).
- **Prior References:** `CRIMSON REQUIEM` (`session-1797275506584873400`), `CORONA IRAE V1` (`session-1797268595217816400`), `REX MUNDI` (`session-1797265217376948300`).
- OBSIDIAN II awaits user approval before expansion. Local exports/obsidian16/revision contains the WAV and reports. 150 BPM, 16 bars plus decay. Estimated guitar pitches 0/31 clashes, five entry offsets 5.57 ms RMS, -9.50 LUFS, -1.64 dBTP. Local revision CLI is uncommitted.

## Lyra's Soul v3.0.0
- Composer Brain is unified in `workers/stem-separator/lyras_soul.json`, `workers/stem-separator/lyras_soul.py` and `crates/lyra-composer/src/producer.md`.
- Master-intact Best-of-N requests Astra audio-token curation. Existing RMS fallback still applies when Astra is skipped or a pick cannot be obtained. Fractional snapped downbeats survive lead placement. The detector still has a nominal-grid fallback, so confirm real downbeats for the 16-bar trial.
- The harmonic verifier rejects zero coverage when required and checks sustained notes across strong beats. Overdubs preserve a 160 ms wet tail and preserve the original samples outside active and tail windows.
- Both Colab submission routes accept model or model_name and return HTTP 409 for a mismatch. The async route removes uploaded conditioning audio when the upstream request fails. Deploy the updated notebook for the controlled L4/A100 trial. Confirm live curation, actual backing harmonic coverage and measured onset alignment before accepting a take.
- Full offline gate passed. Pytest 53 passed, 0 failed or skipped. Cargo workspace 16 passed, 0 failed, 1 live test ignored. Gitleaks 0 findings in the working tree and history. Colab and audio generation were intentionally excluded from this pass.
