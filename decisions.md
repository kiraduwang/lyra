# LYRAV6 Decisions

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


Maintain this root file alongside `RESUME.md` every session. Keep current choices and unresolved decisions separate. Replace stale entries instead of appending a work log.

## Standing Decisions
- **Lyra's Soul — Executable Engine, Never Prompt Theater:** Core flow is `Lyra's Soul -> Composes song with soul -> Edits with audio tokens`. All Composer Brain laws and Producer-Video DAW SOPs live in `workers/stem-separator/lyras_soul.json` + local treatises, are injected verbatim into Astra Call 1 & Call 2, and are enforced by `lyras_soul.verify_soul_composition()` BEFORE rendering.
- **Bar-by-Bar Sight Over Global Averages:** Every ripped stem and reference track must be indexed bar-by-bar (chords, active pitch classes, register) before Astra writes counterpoint. Global key tags alone cause chord-progression clashes.
- **Role-Routed Mastery (No Contradictory Blender):** Assign distinct owners per musical layer (Reference/Rachmaninoff -> Form; Meguro/Chopin -> Harmony; Bach/Mozart/Morricone -> Counterpoint; Kanye/Dre/Quincy/Max Martin -> Sample Flip & Radical Subtraction; Bruce Swedien -> 3D Mix).
- **Hard Code Gates Over Prompt Wishes:** Vocal constraints (`--ripped-vocals-only`), non-stacking automation, dry-first stems, and preserving Astra's mix against heuristic overwrites are enforced in Python code.
- **Thin Rust Shell & Repo Hygiene:** Keep Rust/GPUI frozen as transport/viewer until offline audio proves release-grade. Run `pytest`, `cargo test --workspace`, and `scripts/pre-push-audit.ps1` (`0` leaks) before every push.

## Current Engineering State
- The Colab gateway retains both HTTP 409 model guards. Cell 3 enables both CPU offloads below 40 GiB and disables both at or above 40 GiB. Syntax and simulated 24/40/80 GiB branches passed locally. Restart on Colab only with authorization.
- After peak taming, remove residual low Side with a fourth-order zero-phase 140 Hz filter. Measure true peak on the delivered file after oversampled limiting. Reject invalid meters and failed candidates before listening or publication.
- Require correlation >= 0.98, target ±0.5 LUFS, true peak <= -1 dBTP, lift >= 2.5 dB, increasing Side/Mid and absolute onset error <20 ms when supplied.

## Pending User Choices
- Keep the LYRAV5 native print as the reference until further direction. Keep both leads overlapping. Evaluate the remaining Choir vs Guitar clash (1/22), the pre-drop and the narrower peak by ear. Keep the 16-bar V3 master and original stems intact.

## Cera Negra workflow
- Use the V3 RPP master alone for the reference. Switch to the five trimmed stems for editing. The raw sum exceeds full scale and omits downstream processing. Keep the stock FX template separate.
- Use the LYRAV5 headless pipeline and Lyra's Soul v3. Astra Studio is retired from this workflow. Keep direct REAPER control project-scoped with TwelveTake 1.13.0 and arbitrary actions disabled.

## Lyra's Soul v3.0.0
- Composer Brain is unified in `workers/stem-separator/lyras_soul.json`, `workers/stem-separator/lyras_soul.py` and `crates/lyra-composer/src/producer.md`.
- The one-job limit applies before generation. Compare existing candidates locally.
- The harmonic verifier rejects zero coverage when required and checks sustained notes across strong beats. Overdubs preserve a 160 ms wet tail and preserve the original samples outside active and tail windows.
- Keep the REAPER and native mastering paths mutually exclusive.
