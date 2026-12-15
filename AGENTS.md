# LYRAV6 agent rules

LYRAV6 is the primary headless pipeline on main. Read RESUME.md, memory/RESUME.md, decisions.md and AGENTS.md first. Preserve Cera Negra V3 originals. Keep Lyra's Soul 3.0.0 and local DSP. Use the splitter venv directly and existing scripts. No bare Python, inline PowerShell Python or dependency sync. Keep lyra-ui frozen and do not rebuild lyra.exe. Astra Studio is retired. Require approval for downloads, installations, remote listening, Colab L4/A100 jobs and LoRA training. No paid Cloud Run.

Use native mastering until REAPER meets the true-peak gate. Require enforce_publish_gate, write-once run records, one GPU job per approved invocation and explicit rights clearance for dataset winners. Keep generated media, ledgers and credentials local.

Read and follow these rules on every session (Antigravity, Gemini, Codex/Astra, Claude, or any subagent).

## 1. Security, Verification & Zero-Leak Protocol
- **Official Sources & Approval Gate:** Download or install crates, packages, plugins, binaries, or models strictly from verified official sources (official vendor sites, official GitHub orgs, official registries). Always check SHA-256 (`Get-FileHash -Algorithm SHA256`), Authenticode where signed (`Get-AuthenticodeSignature`), and Windows Defender scan (`MpCmdRun.exe -Scan -ScanType 3`). Never download or install silently without explicit user approval.
- **Zero Secrets & Zero Machine Paths in Git:** Store API keys strictly in Windows Credential Manager (`keyring` + `secrecy::SecretString`). Never commit keys, tokens, service-account JSON files, or hardcoded user paths (`C:\Users\<name>`). Always run `scripts/pre-push-audit.ps1` (`gitleaks` = 0 leaks) before pushing.
- **Local Isolation:** Bind any local IPC/HTTP strictly to `127.0.0.1` or `stdio` (`twelvetake-reaper-mcp==1.13.0`). Keep DSP, stem splitting, MIDI, and REAPER rendering offline.

## 2. Lyra Architecture & UX Rules
- **Clean Dark GPUI Only:** No Liquid Glass. Zero dead, fake, or unwired buttons—every visible control must perform real work.
- **Low Footprint:** Keep idle RAM low, idle CPU near 0% (pause animations when paused/minimized), lock-free zero-allocation audio callbacks, and `#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]` so no console window pops up.
- Desktop release procedures remain suspended.
- **Google AI Pro Colab Budget:** If using Colab L4 GPU (`200 CU/mo`, `$0` overage), enforce a hard 50% safety cap (`100 CU/mo`). Do not spin up paid Cloud Run billing.

## 3. Strict Division of Duties & Permanent Composer Brain Law (`crates/lyra-composer/src/producer.md`)
- **Strict Ownership Boundary (Never Violate):**
  - **GPT-6.3 Astra** ALWAYS owns **100% of all audio and music work**: listening to raw audio files and stems, isolating instruments, composing scores, judging mix/musicality, and refining tracks.
  - **Antigravity / Gemini** owns **Lyra app engineering** (Rust/GPUI UI, REAPER/VST3 infrastructure, security/`gitleaks`, tests, and `reframe`/`sharpen` prompt translation) — NEVER compose music, isolate stems, or substitute for Astra's audio listening.
- All music composition and production inside Lyra and Codex MUST follow `crates/lyra-composer/src/producer.md` (which preserves the full 22-master Composer Brain DNA: Bach, Mozart, Beethoven, Chopin, Rachmaninoff, Debussy, Ravel, Stravinsky, Shostakovich, Shoji Meguro, Nobuo Uematsu, John Williams, Hans Zimmer, Ennio Morricone, Quincy Jones, Kanye West, George Martin, Max Martin, Dr. Dre, Michael Jackson, Prince, and Stevie Wonder):
1. **Write the Musical Score First (`score.json` -> Multi-Track MIDI, Anchored by Human Reference Pacing):** When a user uploads a reference track (analyzed via `workers/stem-separator/reference_anchor.py` / `studio.py op="anchor"` into `reference_blueprint.json`), Astra inherits its human section pacing, energy curve, drop bars, and *tochka* climax bar while composing 100% original motifs, chord progressions, bass motion, counter-melodies, and groove transitions.
2. **Perform With Real REAPER VST3 Instruments + Ripped Vocal & Instrumental Stems Second:**
   - Render composed MIDI parts strictly through **real studio-recorded acoustic instruments via `sfizz.vst3`** (`sfz_piano` Salamander Grand Piano, `sfz_strings`/`sfz_cello`/`sfz_brass`/`sfz_trombone`/`sfz_trumpet`/`sfz_tuba`/`sfz_timpani`/`sfz_harp` VSCO-2-CE Orchestra, `sfz_bass` Upright Bass, `sfz_drums` / `sfz_drums_full` Virtuosity Acoustic Drums — never electronic synth leads over acoustic stems; reserve `Vital.vst3` strictly for deep sub/pad).
   - Compose with clean ripped **vocals and instrumentals** from `exports/stems/` (`catalog.json`) as intact, natural isolated stem phrases (`>= 0.5s`, `<= ±2` semitones, harmonized with written chords).
   - **HARD BAN:** Never use crude Python oscillator synthesis AND never chop polyphonic stems into short grains pitch-warped note-by-note with `scipy.signal.resample` (`flip.py`-style metric-gaming). If a needed real VST3/library is missing, report the gap for approval instead of faking it.
   - **30-Second Proof Sketch First:** Always render a 24–32s studio sketch for user listening approval before expanding into a full 64–96 bar song.
3. **Measure Mastering Third:** Use EBU R128 (`-14.0 ± 0.5 LUFS`, `<= -1.0 dBTP`) and mono/phase sanity checks strictly at final mastering—never distort or chop musical phrasing to chase artificial `masking == 0` or `simultaneous == 1` scores.

## 4. Installed Global Skills & Verification Discipline
- **Prompt Refinement Skills:** `~/.gemini/config/skills/reframe/SKILL.md` and `~/.gemini/config/skills/sharpen/SKILL.md` (from official `cursor/plugins` `pstack`, MIT). Use `reframe` + `sharpen` when translating rough ideas into high-precision engineering prompts.
- **Composer Skill:** `crates/lyra-composer/src/producer.md` (synced with `~/.codex/skills/lyra-compose/SKILL.md`).
- **Audio Audition Skill:** `~/.gemini/config/skills/audio-studio-player/SKILL.md`.
- **Trust But Verify:** Never accept claims or metric JSON files at face value—verify rendered WAVs (non-silent, clean dynamics, actual musical sound), `cargo test --workspace`, `scripts/verify-lyras-soul.ps1`, and `scripts/pre-push-audit.ps1`.

## New-song production gates after JUDICIUM
- Read memory/RESUME.md for the latest findings. Start with one original motif, a contrasting answer and one peak. Write space into the score. Audition real raw phrases. Never use a low-detail SFZ mockup as the default full orchestra or send a rigid MIDI guide through a full cover by default.
- Before rendering, rebuild both source lead sheets and run lyras_soul.verify_soul_composition with real ranges and the current plan. Require exports/lyras_soul_verification.json passed=true and meaningful strong-beat coverage. Reject stale reports, missing maps and zero checks. Review sustained notes and chords by ear. Recheck after backing analysis and after edits.
- Limit the first experiment to 16 bars, eight choir then eight guitar. A uses intact XL-SFT or XL-Turbo instrumental stereo with 30-40 acoustic prompt words and structural cues. B tests individually phrased sfizz CC1/CC11 plus L4 lego support. Use identical real phrases in both. No Demucs pass on the generated master. Keep VSCO-2-CE out of the main backbone.
- Measure each backing's actual downbeats and bar chords before placing Dies_Vocals or Bloomi_Guitar. Match phrase attacks and internal accents to measured beats, targeting under 20 ms RMS. Never assume a fixed BPM grid or reuse a transposition blindly.
- Carve 0.5-1 bar before each entry, pass the lead between sections and reserve one climax. Test zero-phase Mid-only dynamic cuts of 1.8 dB at 1.2-2.6 kHz and shared early reflections up to 45 ms. These are production targets awaiting listening tests.
- Audition both prints at -9.5 LUFS, true peak <= -1 dBTP and stereo correlation >= 0.98 below 140 Hz. Report actual harmonic collisions with denominator, section contrast in dB and onset errors in ms. Leave taste, choir/guitar balance, paid instruments and expansion to the user.

### Controlled comparison requirements
- Before generation demand zero strong-beat clashes with real coverage, contrary motion >=35%, velocity SD >=4 per pitched track. Validate again against each measured backing. Require >=2.5 dB intro-to-climax stereo RMS lift and wider Side/Mid at the peak.
- XL-SFT or XL-Turbo plus 4B LM for reference generation. Base only for lego/extract. Compare 3-4 Louis reference takes and 1-2 guitar-only covers at 0.28. Never silently ignore reference inputs or downgrade models. Keep drum crush off by default. Stage active lead between -1 and 0 dB relative to the bed. Use +1.2 dB Side air above 7 kHz at mastering.

## Finalizing a v6 take

When the user selects or finalizes a winner, run `lyra_hybrid_daw.py select` with its run manifest, the rejected manifests and the measured genre lane and knob arm. The command invokes `auto_record_selection`. Pass `--rights-cleared` only when the user has confirmed it. Keep the ledger, centroid updates, and golden bars local. Do not hand-edit the ledger.
