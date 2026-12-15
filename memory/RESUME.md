# Lyra production handoff

Read RESUME.md, decisions.md and AGENTS.md. Cera Negra V3 is the sole active song. Keep audio, sessions, credentials and endpoints local.

- The current audition is `exports/cera-negra-v3/Cera Negra V3 - Lyra v4 Master.wav`, printed from the existing mix with the native impact bus. Keep the original WAV and RPP intact. The RPP still references the original master.
- Identical gate windows (0–6.12 s and 18.36 s through the tail) give original → v4 low correlation 0.9943 → 0.9998, loudness -9.54 → -9.52 LUFS, true peak -1.24 → -1.05 dBTP and lift 12.39 → 13.26 dB. New Side/Mid 0.210 → 0.646. Onset error unavailable. User listening decision pending.
- Headless v4 pipeline, Lyra's Soul remains v3.0.0. Only Cera Negra V3 is active. No desktop rebuild, paid Cloud Run, Colab submission or remote listening in this pass.
- Offline verification passed 60 pytest tests and 16 Rust workspace tests, with one live Rust test ignored. Gitleaks found zero leaks in the tree and history.
- The Colab gateway retains both HTTP 409 model guards. Cell 3 enables both CPU offloads below 40 GiB and disables both at or above 40 GiB. Syntax and simulated 24/40/80 GiB branches passed locally. Restart on Colab only with authorization.


## Verified fixes and limits
- Both 91.58 s XL-SFT cover attempts exhausted L4 VRAM (352 MiB allocation with only 77 or 97 MiB free). HTTP 200 on query_result only indicated successful polling. Cloudflare masked the bridge's 502. Check task status and the ACE process log before resubmitting.
- Notebook commit c3d5f89 sets ACESTEP_INIT_LLM=false, ACESTEP_OFFLOAD_TO_CPU=true and PYTORCH_ALLOC_CONF=expandable_segments:True before server startup. Batch size one. Failed tasks and missing files now return distinct 422 messages. Restart the server with this notebook for changes to apply. One full cover subsequently completed. Keep credentials process-only and disconnect the L4 after verifying download.
- The superseded diagnostic session was deleted on request. Do not restore, benchmark or revise unrelated songs.

## Gates for future production
- Before rendering, rebuild both source lead sheets and run lyras_soul.verify_soul_composition with real ranges and the current plan. Require exports/lyras_soul_verification.json passed=true and meaningful strong-beat coverage. Reject stale reports, missing maps and zero checks. Review sustained notes and chords by ear. Recheck after backing analysis and after edits.
- Keep both Cera leads overlapping. Check harmonic coverage in both directions. Avoid a Demucs round trip on the intact master.
- Measure each backing's actual downbeats and bar chords before placing Dies_Vocals or Bloomi_Guitar. Match phrase attacks and internal accents to measured beats, targeting under 20 ms RMS. Never assume a fixed BPM grid or reuse a transposition blindly.
- Carve 0.5-1 bar before each entry, pass the lead between sections and reserve one climax. Test zero-phase Mid-only dynamic cuts of 1.8 dB at 1.2-2.6 kHz and shared early reflections up to 45 ms. These are production targets awaiting listening tests.
- Audition both prints at -9.5 LUFS, true peak <= -1 dBTP and stereo correlation >= 0.98 below 140 Hz. Report actual harmonic collisions with denominator, section contrast in dB and onset errors in ms. Leave taste, choir/guitar balance, paid instruments and expansion to the user.

## Lyra's Soul v3.0.0
- Composer Brain is unified in `workers/stem-separator/lyras_soul.json`, `workers/stem-separator/lyras_soul.py` and `crates/lyra-composer/src/producer.md`.
- Master-intact Best-of-N requests Astra audio-token curation. Existing RMS fallback still applies when Astra is skipped or a pick cannot be obtained. Fractional snapped downbeats survive lead placement. The detector still has a nominal-grid fallback, so confirm real downbeats for the 16-bar trial.
- The harmonic verifier rejects zero coverage when required and checks sustained notes across strong beats. Overdubs preserve a 160 ms wet tail and preserve the original samples outside active and tail windows.
- Re-run hit_critic.py with the premaster and baseline WAVs plus explicit intro and climax times for a local comparison. The optional --output saves only a passing new file.
