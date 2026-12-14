# Lyra Decisions

Maintain this root file alongside `RESUME.md` every session. Keep current choices and unresolved decisions separate. Replace stale entries instead of appending a work log.

## Standing Decisions
- **Lyra's Soul — Executable Engine, Never Prompt Theater:** Core flow is `Lyra's Soul -> Composes song with soul -> Edits with audio tokens`. All Composer Brain laws and Producer-Video DAW SOPs live in `workers/stem-separator/lyras_soul.json` + local treatises, are injected verbatim into Astra Call 1 & Call 2, and are enforced by `lyras_soul.verify_soul_composition()` BEFORE rendering.
- **Bar-by-Bar Sight Over Global Averages:** Every ripped stem and reference track must be indexed bar-by-bar (chords, active pitch classes, register) before Astra writes counterpoint. Global key tags alone cause chord-progression clashes.
- **Role-Routed Mastery (No Contradictory Blender):** Assign distinct owners per musical layer (Reference/Rachmaninoff -> Form; Meguro/Chopin -> Harmony; Bach/Mozart/Morricone -> Counterpoint; Kanye/Dre/Quincy/Max Martin -> Sample Flip & Radical Subtraction; Bruce Swedien -> 3D Mix).
- **Hard Code Gates Over Prompt Wishes:** Vocal constraints (`--ripped-vocals-only`), non-stacking automation, dry-first stems, and preserving Astra's mix against heuristic overwrites are enforced in Python code.
- **Thin Rust Shell & Repo Hygiene:** Keep Rust/GPUI frozen as transport/viewer until offline audio proves release-grade. Run `pytest`, `cargo test --workspace`, and `scripts/pre-push-audit.ps1` (`0` leaks) before every push.

## Current Engineering State
- **Clean "Mog Suno" Master-Intact Pipeline** implemented & verified (`48/48` Python tests, `16/16` Rust tests, `0` `gitleaks` leaks, `0` Astra tokens spent):
  - `score_engine.py`: `overdub_lead_on_intact_master()` (Mid-only zero-phase `1.2–2.6 kHz` dynamic pocket, active-window `-0.5 dB` staging, 45ms early room on lead only, `<140 Hz` mono lock, `_declick_and_tame_peaks`) + `apply_impact_master_bus()` (`-9.5 LUFS` Impact Master default / `-14.0` Streaming, Side-only `>7 kHz` air, `<= -1.0 dBTP`).
  - `lyra_hybrid_daw.py`: `--master-intact` skips `htdemucs_6s` on our own GPU stereo master, `_parallel_drum_crush` default `blend=0.0`, `--ace-backend colab-text2music`, `--ace-model acestep-v15-xl-sft`, `--num-takes`, downbeat-snapped `Bloomi_Guitar`, and dense 30–40 word tag captions.
  - `hit_critic.py`: configurable `target_lufs` so `-9.5 LUFS` Impact masters are not penalized.

## Pending User Choices
- Approved two text and two guitar-only cover takes at strength 0.28, all XL SFT. D minor, 152 BPM, Latin Dies Irae choir only. Intact stereo masters, no Demucs or VSCO. Aim for -9.5 LUFS and at most -1 dBTP. GitHub push remains pending.
