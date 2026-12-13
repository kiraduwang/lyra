# Lyra Composer — Allowlisted Musical Macro Tools (`docs/TOOLS.md`)

All 12 tools below are strictly validated in Rust (`lyra-composer::validate_tool_call`) before anything reaches REAPER or disk. Every edit is wrapped in **one atomic REAPER Undo block** with **Keep It / Go Back**. Raw `run_action` / `run_action_by_name` remain disabled.

*Refined via read-only producer review by `gpt-6.3-astra`.*

| # | Tool | Validated Arguments |
|---|---|---|
| 1 | `write_midi_clip` | `track_id: 1..=256`, `bar_start < bar_end <= 2048`, `notes` (pitch `0..=127`, velocity `1..=127`, start/duration ticks) or `abc_notation`, optional `chords`, optional `bpm`/`key`/`scale` override (defaults to project) |
| 2 | `create_abc_takes` | `track_id: 1..=256`, `bar_start < bar_end <= 2048`, `direction`, `variation_strength: 0.0..=1.0`, `preserve_elements` |
| 3 | `set_stem_vibe` | `stem` (1..64 chars), `volume_db: -60.0..=12.0`, `pan: -1.0..=1.0`, `tilt_eq: -12.0..=12.0`, optional `bar_start < bar_end <= 2048` (section-specific automation) |
| 4 | `swap_to_real_vst3` | `stem`, `bar_start < bar_end <= 2048`, `preset` |
| 5 | `inpaint_bars` | `bar_start < bar_end <= 2048`, `prompt` |
| 6 | `generate_hook_draft` | `duration_secs: 4.0..=600.0`, `prompt`, optional `bpm: 40..=240`, `key`, `time_sig` |
| 7 | `split_bar_range` | `bar_start < bar_end <= 2048`, `profile` |
| 8 | `apply_groove_assist` | `track_id: 1..=256`, `swing: 0.0..=0.5`, `timing_humanize: 0.0..=1.0`, `velocity_humanize: 0.0..=1.0`, `subdivision` (`"1/8"` \| `"1/16"`), optional `bar_start < bar_end <= 2048` |
| 9 | `write_performance_fx` | `target_stem`, `fx_kind`, `intensity: 0.0..=1.0`, `curve` (`"linear"` \| `"exp"` \| `"scurve"`), `bar_start < bar_end <= 2048` |
| 10 | `bounce_listen_window` | `bar_start < bar_end <= 2048` (opt-in "Let Lyra Listen" only) |
| 11 | `match_genre_brain` | `brain_name`, `strength: 0.0..=1.0` |
| 12 | `undo_last_block` | none |
| 13 | `generate_vital_preset` | `preset_name` (1..64 safe chars), `sound_description`, `vital_json` (validated JSON written inside song folder for `Vital.vst3`) |
| 14 | `create_jsfx_effect` | `effect_name` (1..64 safe chars), `target_stem`, `jsfx_code` (sandboxed REAPER JSFX DSP script, no file/system I/O) |
| 15 | `tune_vocals` | `track_id: 1..=256`, `key`, `scale`, `correction_speed_ms: 5.0..=250.0` (drives REAPER built-in ReaTune) |
