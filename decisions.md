# Lyra Decisions

## v5 headless production
- Cera Negra V3 remains the sole active song. Originals unchanged. No live generation, paid jobs, installs or remote listening. Keep Soul v3 and the desktop unchanged.
- Use enforce_publish_gate for final stereo prints. Missing onset, grid or automation evidence is advisory. Exhausted unverified MIDI blocks rendering. Run manifests are write-once. Only human-approved rights-cleared winners qualify for the local LoRA ledger export.
- Internal bars are zero-based and half-open. CLI repaint bars are one-based inclusive. Cell 3 caches repaint keys for the gateway process lifetime. Repaint allows two retries, a 300 s polling budget and one GPU job. Restarting loses the cache. LoRA training, activation and live repaint remain unverified and require approval.
- Cera native targets −1.05 and −1.20 measured −1.10 and −1.25 dBTP. At matched loudness native reached −9.48 LUFS and −1.17 dBTP. The REAPER float comparison reached −9.51 LUFS and +3.76 dBTP, rejected. Do not publish the REAPER print. Musical windows end at 24.48 s. Guitar/choir masking advisory covers 2.2 seconds.
- Isolated REAPER profile indexed TDR Nova 2.2.3 and Kotelnikov 1.6.7. The generated two-item template passed impulse PDC at 0 ms with nonzero residual. Rescan VST paths in the main profile before use. Review limiter settings before any tone decision.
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
- Review the Cera Negra v4 master against its original V3 master before expansion. Keep both leads overlapping. Evaluate the remaining Choir vs Guitar clash (1/22), the pre-drop and the narrower peak by ear. Keep the 16-bar V3 master and original stems intact.

## Cera Negra workflow
- Use the V3 RPP master alone for the reference. Switch to the five trimmed stems for editing. The raw sum exceeds full scale and omits downstream processing. Keep the stock FX template separate.
- Use the Lyra v5 headless pipeline and Lyra's Soul v3. Astra Studio is retired from this workflow. Keep direct REAPER control project-scoped with TwelveTake 1.13.0 and arbitrary actions disabled.

## Lyra's Soul v3.0.0
- Composer Brain is unified in `workers/stem-separator/lyras_soul.json`, `workers/stem-separator/lyras_soul.py` and `crates/lyra-composer/src/producer.md`.
- The one-job limit applies before generation. Compare existing candidates locally.
- The harmonic verifier rejects zero coverage when required and checks sustained notes across strong beats. Overdubs preserve a 160 ms wet tail and preserve the original samples outside active and tail windows.
- Keep the REAPER and native mastering paths mutually exclusive.
