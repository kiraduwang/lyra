# LYRAV6 production handoff

## Lyra v6 headless workflow
- Use the v6 CLI with Soul v3 and the existing splitter venv. Leave the desktop and Cera Negra V3 originals intact.
- Astra audio review is stateless and uses GPT-6.3 Astra at medium with a strict preflight input cap below 250,000 tokens. Director plans evaluate up to two prepared REAPER variants under a remote GPU lock.
- Finalize an explicit winner with the hybrid CLI `select` command. It records winner and rejected audio by SHA-256 and queues rights-cleared centroid updates. Golden bars use half-open ranges.
- Scout-16 writes a Colab plan. Evaluators and PEFT run in Colab only after approval. Bootstrap the lane with rights-cleared positive and negative examples first. Final stereo outputs still require PEP before audition.
- See `docs/lyra_v6.md` for syntax, evaluator sources, and live checks still pending. The active LEVITICO LoRA training session was left alone.
- Offline verification passed 80 pytest tests, 16 Rust tests with one live test ignored, and gitleaks reported zero findings.


## LYRAV5 headless production
- Use LYRAV5 on main with Lyra's Soul 3.0.0. The preferred baseline is `exports/cera-negra-v3/Cera Negra V3 - LYRAV5 Native.wav`. Kevin prefers this print overall and flagged guitar quality and abrupt later transitions. No song edits requested.
- Native target −1.20 dBTP measured −9.58 LUFS, −1.25 dBTP, low correlation 0.9998 and 13.21 dB lift through bar 16 excluding the tail.
- Cera Negra V3 remains the sole active song. Originals unchanged. No live generation, paid jobs, installs or remote listening. Keep Soul v3 and the desktop unchanged.
- Use enforce_publish_gate for final stereo prints. Missing onset, grid or automation evidence is advisory. Exhausted unverified MIDI blocks rendering. Run manifests are write-once. Only human-approved rights-cleared winners qualify for the local LoRA ledger export.
- Internal bars are zero-based and half-open. CLI repaint bars are one-based inclusive. Cell 3 caches repaint keys for the gateway process lifetime. Repaint allows two retries, a 300 s polling budget and one GPU job. Restarting loses the cache. LoRA training, activation and live repaint remain unverified and require approval.
- Cera native targets −1.05 and −1.20 measured −1.10 and −1.25 dBTP. At matched loudness native reached −9.48 LUFS and −1.17 dBTP. The REAPER float comparison reached −9.51 LUFS and +3.76 dBTP, rejected. Do not publish the REAPER print. Musical windows end at 24.48 s. Guitar/choir masking advisory covers 2.2 seconds.
- Isolated REAPER profile indexed TDR Nova 2.2.3 and Kotelnikov 1.6.7. The generated two-item template passed impulse PDC at 0 ms with nonzero residual. The main REAPER cache also lists both plugins. A one-second template render completed in that profile. Review limiter settings before any tone decision.
- Offline verification passed 72 pytest tests, 16 Rust tests and zero leaks. One live Rust test ignored.


Read RESUME.md, decisions.md and AGENTS.md. Cera Negra V3 is the sole active song. Keep audio, sessions, credentials and endpoints local.

- The earlier audition was `exports/cera-negra-v3/Cera Negra V3 - Lyra v4 Master.wav`, printed from the existing mix with the native impact bus. Keep the original WAV and RPP intact. The RPP still references the original master.
- Identical gate windows (0–6.12 s and 18.36 s through the tail) give original → v4 low correlation 0.9943 → 0.9998, loudness -9.54 → -9.52 LUFS, true peak -1.24 → -1.05 dBTP and lift 12.39 → 13.26 dB. New Side/Mid 0.210 → 0.646. Onset error unavailable. The LYRAV5 native print supersedes this audition.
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
- The one-job limit applies before generation. Compare existing candidates locally.
- The harmonic verifier rejects zero coverage when required and checks sustained notes across strong beats. Overdubs preserve a 160 ms wet tail and preserve the original samples outside active and tail windows.
- Re-run hit_critic.py with the premaster and baseline WAVs plus explicit intro and climax times for a local comparison. The optional --output saves only a passing new file.
