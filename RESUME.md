# LYRAV6 headless pipeline

## Lyra v6 headless workflow
- Use the v6 CLI with Soul v3 and the existing splitter venv. Leave the desktop and Cera Negra V3 originals intact.
- Astra audio review is stateless and uses GPT-6.3 Astra at medium with a strict preflight input cap below 250,000 tokens. Director plans evaluate up to two prepared REAPER variants under a remote GPU lock.
- Finalize an explicit winner with the hybrid CLI `select` command. It records winner and rejected audio by SHA-256 and queues rights-cleared centroid updates. Golden bars use half-open ranges.
- Scout-16 writes a Colab plan. Evaluators and PEFT run in Colab only after approval. Bootstrap the lane with rights-cleared positive and negative examples first. Final stereo outputs still require PEP before audition.
- See `docs/lyra_v6.md` for syntax, evaluator sources, and live checks still pending. The active LEVITICO LoRA training session was left alone.
- Offline verification passed 80 pytest tests, 16 Rust tests with one live test ignored, and gitleaks reported zero findings.


## LEVITICO | Phase A
- Local prep completed. Preserve Cera Negra V3 as the baseline. Next brief is LEVITICO, instrumental gothic corrido-symphonic with Latin choir, using Dopamina and Mozart's Dies Irae as references. Await genre confirmation, trained checkpoint directory and explicit GO before Phase B.
- Local ceranegra_v1 dataset contains 45 verified 48 kHz stereo PCM24 clips from eight Opus sources, 1515.834 s. Decoded with 4 dB attenuation and split at 35 s. Default instrumental labels and fallback tempo/key estimates require review. No upload, training, or remote calls performed.
- Main REAPER impulse passed at 0 ms and 0.1344 peak residual. Matched wet print still fails true peak. The revised training notebook performs a four-seed blind comparison. Verify the actual adapter archive and renders before selecting an adapter.

## LYRAV5 headless production
- Use LYRAV5 on main with Lyra's Soul 3.0.0. The preferred baseline is `exports/cera-negra-v3/Cera Negra V3 - LYRAV5 Native.wav`. Kevin prefers this print overall and flagged guitar quality and abrupt later transitions. No song edits requested.
- Native target −1.20 dBTP measured −9.58 LUFS, −1.25 dBTP, low correlation 0.9998 and 13.21 dB lift through bar 16 excluding the tail.
- Cera Negra V3 remains the protected baseline. Originals unchanged. No live generation, paid jobs, installs or remote listening. Keep Soul v3 and the desktop unchanged.
- Use enforce_publish_gate for final stereo prints. Missing onset, grid or automation evidence is advisory. Exhausted unverified MIDI blocks rendering. Run manifests are write-once. Only human-approved rights-cleared winners qualify for the local LoRA ledger export.
- Internal bars are zero-based and half-open. CLI repaint bars are one-based inclusive. Cell 3 caches repaint keys for the gateway process lifetime. Repaint allows two retries, a 300 s polling budget and one GPU job. Restarting loses the cache. LoRA training, activation and live repaint remain unverified and require approval.
- Cera native targets −1.05 and −1.20 measured −1.10 and −1.25 dBTP. At matched loudness native reached −9.48 LUFS and −1.17 dBTP. The REAPER float comparison reached −9.51 LUFS and +3.76 dBTP, rejected. Do not publish the REAPER print. Musical windows end at 24.48 s. Guitar/choir masking advisory covers 2.2 seconds.
- Isolated REAPER profile indexed TDR Nova 2.2.3 and Kotelnikov 1.6.7. The generated two-item template passed impulse PDC at 0 ms with nonzero residual. The main REAPER cache also lists both plugins. A one-second template render completed in that profile. Review limiter settings before any tone decision.
- Offline verification passed 72 pytest tests, 16 Rust tests and zero leaks. One live Rust test ignored.

- The Colab gateway retains both HTTP 409 model guards. Cell 3 enables both CPU offloads below 40 GiB and disables both at or above 40 GiB. Syntax and simulated 24/40/80 GiB branches passed locally. Restart on Colab only with authorization.


Read `RESUME.md`, `memory/RESUME.md` and `decisions.md` at the start of every Lyra session, followed by `AGENTS.md` and only the files needed for the job. Before stopping, update both root files in place and commit only those documents unless instructed otherwise. Keep this file under 150 lines. Archive superseded work outside this summary. Do not use `ledger/`.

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
- The earlier audition was `exports/cera-negra-v3/Cera Negra V3 - Lyra v4 Master.wav`, printed from the existing mix with the native impact bus. Keep the original WAV and RPP intact. The RPP still references the original master.
- Identical gate windows (0–6.12 s and 18.36 s through the tail) give original → v4 low correlation 0.9943 → 0.9998, loudness -9.54 → -9.52 LUFS, true peak -1.24 → -1.05 dBTP and lift 12.39 → 13.26 dB. New Side/Mid 0.210 → 0.646. Onset error unavailable. The LYRAV5 native print supersedes this audition.
- V3 uses the revised Dopamina guitar phrases and Dies Irae choir with overlapping leads. See `revision.json`, `dossier.json`, `checks.json` and `metrics.json`. Reported strong-beat clashes are Guitar vs Choir 0/22 and Choir vs Guitar 1/22 (V2 3/24 each). Both checks pass with a pre-drop warning. The verification score has empty tracks while the render applies gain arcs. V3 master RMS falls from -14.45 to -24.39 dBFS over plan windows 10.5–10.9 and 11.5–11.9.
- Verified REAPER 7.86 and uv/uvx 0.13.15. Installed TwelveTake 1.13.0 Lua bridge and autostart after PyPI SHA-256 comparison, bundled script comparison and Defender scan. Codex already had project-only paths and actions disabled. Read project summary and all six items through MCP. GitHub main is the shared LYRAV5 branch.
- Use the headless Lyra pipeline with Soul v3. Keep Astra Studio retired.
- Revision CLI is now tracked. Local producer note remains separate.

## Lyra's Soul v3.0.0
- Composer Brain is unified in `workers/stem-separator/lyras_soul.json`, `workers/stem-separator/lyras_soul.py` and `crates/lyra-composer/src/producer.md`.
- The one-job limit applies before generation. Compare existing candidates locally.
- The harmonic verifier rejects zero coverage when required and checks sustained notes across strong beats. Overdubs preserve a 160 ms wet tail and preserve the original samples outside active and tail windows.
- templates/Lyra_Master.rpp accepts Backing_Master.wav and Lead.wav. The native chain remains the passing option.
