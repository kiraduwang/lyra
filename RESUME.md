# Lyra & Astra Resume

Read `RESUME.md` and `decisions.md` at the start of every Lyra session, followed by `AGENTS.md` and only the files needed for the job. Before stopping, update both root files in place and commit only those documents unless instructed otherwise. Keep this file under 150 lines. Archive superseded work outside this summary. Do not use `ledger/`.

## Current system architecture (local working tree — Lyra's Soul v2)
- **Lyra's Soul (`workers/stem-separator/lyras_soul.json` + `lyras_soul.py`):**
  - Core flow: **Lyra's Soul -> Composes song with soul -> Edits with audio tokens**.
  - Replaces the old 1-sentence hardcoded prompt buzzword with a real role-routed brain (22 master composers/producers + 5 Producer-Video DAW SOPs) plus automatic ingestion of local Markdown treatises (`composer_brain.md`, `composer_treatise.md`, `crates/lyra-composer/src/producer.md`).
  - Extracts beat-synchronous **bar-by-bar harmonic lead sheets** (detected chord, active pitch classes, energy dB, and dominant frequency register) from every active/ripped stem and writes `exports/lyras_soul_dossier.json`.
  - Injects Lyra's Soul, producer-video SOPs, and per-bar stem chord maps directly into Astra Call 1 and Call 2.
  - Runs an **executable pre-render verifier (`verify_soul_composition`)** BEFORE REAPER renders (checking strong-beat chord clashes vs ripped stems, playable ranges, Bach/Mozart contrary motion, humanized dynamics, pre-drop subtraction, and `--ripped-vocals-only`), writing `exports/lyras_soul_verification.json` and auto-running a targeted repair turn (`--max-repair-turns`, default 1) on violations.
- **Lean Hybrid AI DAW (`scripts/lyra_hybrid_daw.py` + `score_engine.py` + `hit_critic.py`):**
  - Hard `--ripped-vocals-only` gate (instrumental-only Path A + omit ACE `Vocals`), opt-in `--auto-sfz-sketch` and `--with-transitions` (default OFF), removed post-Astra `hit_critic` overwrite, fixed same-title `before` A/B session linking, clamped region markers, non-stacking `gain_db` automation, orchestral `sfizz.vst3` micro-timing humanization, zeroed default stem double-reverb/tanh saturation, and timestamped abrupt-jump reporting.

## Prior reference — REX MUNDI
- Prior A/B reference — **`REX MUNDI`** (`D minor`, `136 BPM`, `60.0s`, 11 tracks, `Lyra.rpp`, A/B linked to `session-1797265034290167300`), `100.0/100` Hit-DNA, `-13.6 LUFS`, `-1.33 dBTP`.

## CORONA IRAE V1 — Engineering Findings & Immediate Verification Sprint
- Active session `session-1797268595217816400` remains untouched (`75.0000s`, `24-bit/48kHz`, `-13.6 LUFS`, `-1.73 dBTP`; flagged `13.09 dB` jump confirmed at `1.00s` / bar `0.63`).
- **Next Step (Verify & Push):**
  1. Run `pytest workers/stem-separator/`, `cargo test --workspace`, and `.\scripts\pre-push-audit.ps1` (`0` leaks).
  2. Prototype on an 8-bar Chorus drop fixture: verify `exports/lyras_soul_dossier.json` and `exports/lyras_soul_verification.json` against real ripped stems (`vino_tinto`, `blooming_villain`, `dies_irae`) and benchmark `sheetsage-infer` / `basic-pitch` + `pedalboard` vs headless REAPER before spending full-song Astra calls.
