# Lyra Decisions

Maintain this root file alongside `RESUME.md` every session. Keep current choices and unresolved decisions separate. Replace stale entries instead of appending a work log.

## Standing Decisions
- **Clear Role Split:** Astra owns musical direction, audio-token listening, custom Mozart/Rachmaninoff counterpoint composition, and Council grading; Antigravity owns DAW/DSP infrastructure, local verification (`--skip-astra`), and GitHub/security hygiene.
- **Real Studio Instruments Only (No Suno Slop / No Synths):** Treat `ACE-Music-V1-Flash` as a **Live-Room Session Recorder** feeding `exports/stems/catalog.json`, paired strictly with real REAPER `sfizz.vst3` acoustic instruments (`REAL_STUDIO_SFZ_PRESETS`), cleaned ripped stems (`stem_cleaner.py`), Composer Brain (`crates/lyra-composer/src/producer.md` + `composer_treatise.md`), and Producer Video arrangement cues.
- **Vocals Over Full Band & True Fusion:** Never isolate vocals dry or run abrupt turn-taking pop-ins; layer vocals over full-band backing with `1.0–3.2 kHz` unmasking pocket, strict `<140 Hz` mono bass, beat-locked `target_bars` phrases (`<= +/-2.0st`), and 2-pass EBU R128 mastering (`-14.0 +/- 0.5 LUFS`, `<= -1.0 dBTP`).
- **Astra Token Discipline:** Develop, test, and run autonomous mix loops (`hit_critic.py`) locally with `--skip-astra` (`0` Astra tokens); spend Astra's remaining song budget only on explicit user **GO** in 2-call ultra-lean mode.
- **Repo Hygiene & Security:** Keep all generated audio and local GGUF/Demucs weights under ignored `exports/` and `models/`; zero hardcoded private machine paths or secrets; pass `scripts/pre-push-audit.ps1` (`0` leaks) before every push.

## Current engineering handoff
Gemini may review and test the three in-flight Python changes offline. Keep the current master, stems, plans, session pointer and project untouched. Treat the automated score as technical evidence only. Leave listening and any musical revision to Astra and the user. Preserve the working tree. Do not reapply a patch to files that already contain the changes.

## Pending User Choices
- Review CORONA IRAE V1 against REX MUNDI. Confirm the transition is intentional and only Dies Irae chanting is audible before approval. V1 opened for user listening. Wait for feedback before a revision.
