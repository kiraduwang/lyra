# Lyra Decisions

Maintain this root file alongside `RESUME.md` every session. Keep current choices and unresolved decisions separate. Replace stale entries instead of appending a work log.

## Standing Decisions
- **Lyra's Soul — Executable Engine, Never Prompt Theater:** Core flow is `Lyra's Soul -> Composes song with soul -> Edits with audio tokens`. All Composer Brain laws and Producer-Video DAW SOPs live in `workers/stem-separator/lyras_soul.json` + local treatises, are injected verbatim into Astra Call 1 & Call 2, and are enforced by `lyras_soul.verify_soul_composition()` BEFORE rendering.
- **Bar-by-Bar Sight Over Global Averages:** Every ripped stem and reference track must be indexed bar-by-bar (chords, active pitch classes, register) before Astra writes counterpoint. Global key tags alone cause chord-progression clashes.
- **Role-Routed Mastery (No Contradictory Blender):** Assign distinct owners per musical layer (Reference/Rachmaninoff -> Form; Meguro/Chopin -> Harmony; Bach/Mozart/Morricone -> Counterpoint; Kanye/Dre/Quincy/Max Martin -> Sample Flip & Radical Subtraction; Bruce Swedien -> 3D Mix).
- **Hard Code Gates Over Prompt Wishes:** Vocal constraints (`--ripped-vocals-only`), non-stacking automation, dry-first stems, and preserving Astra's mix against heuristic overwrites are enforced in Python code.
- **Thin Rust Shell & Repo Hygiene:** Keep Rust/GPUI frozen as transport/viewer until offline audio proves release-grade. Run `pytest`, `cargo test --workspace`, and `scripts/pre-push-audit.ps1` (`0` leaks) before every push.

## Current Engineering State
- Headless v4 pipeline, Lyra's Soul remains v3.0.0. Only Cera Negra V3 is active. No desktop rebuild, paid Cloud Run, Colab submission or remote listening in this pass.
- Offline verification passed 60 pytest tests and 16 Rust workspace tests, with one live Rust test ignored. Gitleaks found zero leaks in the tree and history.
- The Colab gateway retains both HTTP 409 model guards. Cell 3 enables both CPU offloads below 40 GiB and disables both at or above 40 GiB. Syntax and simulated 24/40/80 GiB branches passed locally. Restart on Colab only with authorization.
- After peak taming, remove residual low Side with a fourth-order zero-phase 140 Hz filter. Measure true peak on the delivered file after oversampled limiting. Reject invalid meters and failed candidates before listening or publication.
- Require correlation >= 0.98, target ±0.5 LUFS, true peak <= -1 dBTP, lift >= 2.5 dB, increasing Side/Mid and absolute onset error <20 ms when supplied.

## Pending User Choices
- Review the Cera Negra v4 master against its original V3 master before expansion. Keep both leads overlapping. Evaluate the remaining Choir vs Guitar clash (1/22), the pre-drop and the narrower peak by ear. Keep the 16-bar V3 master and original stems intact.

## Cera Negra workflow
- Use the V3 RPP master alone for the reference. Switch to the five trimmed stems for editing. The raw sum exceeds full scale and omits downstream processing. Keep the stock FX template separate.
- Use the Lyra v4 headless pipeline and Lyra's Soul v3. Astra Studio is retired from this workflow. Keep direct REAPER control project-scoped with TwelveTake 1.13.0 and arbitrary actions disabled.

## Lyra's Soul v3.0.0
- Composer Brain is unified in `workers/stem-separator/lyras_soul.json`, `workers/stem-separator/lyras_soul.py` and `crates/lyra-composer/src/producer.md`.
- Master-intact Best-of-N requests Astra audio-token curation. Existing RMS fallback still applies when Astra is skipped or a pick cannot be obtained. Fractional snapped downbeats survive lead placement. The detector still has a nominal-grid fallback, so confirm real downbeats for the 16-bar trial.
- The harmonic verifier rejects zero coverage when required and checks sustained notes across strong beats. Overdubs preserve a 160 ms wet tail and preserve the original samples outside active and tail windows.
- TDR Nova and Kotelnikov x64 are installed per user. REAPER discovery and a saved mastering template still require validation. No FX binary chunks were constructed for the new template path.
