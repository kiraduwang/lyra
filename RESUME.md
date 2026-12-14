# Astra resume

Read RESUME.md and decisions.md at the start of every Lyra session, followed by AGENTS.md and only the files needed for the job. Before stopping, update both root files in place and commit only those documents unless instructed otherwise. Keep this file under 150 lines. Archive superseded work outside this summary. Do not use ledger/.

## Current state
Music work paused by user. Do not resume automatically.
Contraluz is a 24-bar E minor sketch at 136 BPM. Local audio stays under ignored exports/. No Rust or UI changes requested.
- Lane A candidate is exports/session-1797225338124000000. Auditioned the complete pass-0.wav and excerpts from all nine stems. Piano attacks dominated, guitar entered abruptly and the climax buried the trumpet. Studio mastering rejected the print at -14.52 LUFS and -1.16 dBTP. No approved master.
- Lane B candidate is exports/session-1797265954685000000. The render started before the pause. Its outcome is unverified. Check target/contraluzB.log and actual files. exports/astra_score.json contains the revision. It softens piano and sampled entrances, adds pickup drums and string continuity, and raises trumpet, strings and cello.
- REAPER returned exit code 3221226505 after writing the individual A WAVs. The local scratch runner stage3/checkprint.py in the ChatGPT workspace allowed that specific failure only after checking new, finite, non-silent 44.1 kHz stereo files within five frames of expected duration. This is not a clean engine pass.
- No new active session was selected. Do not assume exports/current.txt exists.

## Next authorized music job
1. Confirm whether B completed. Check session.json before against A, score, region boundaries, sfizz ranges, stem integrity and Lyra.rpp. Report reproducible exit failures to app engineering.
2. Listen to B directly and compare with A. Verify 24-bit 48 kHz WAV, -14 ±0.5 LUFS, true peak at most -1 dBTP and correlation below 120 Hz at least +0.70. Never pass a failed print on rounded numbers.
3. Only after verification and user resumption, activate B if appropriate. Report in six lines with actual paths and direction options. Do not expand without approval.
