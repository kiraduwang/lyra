# LYRAV5 Gemini workspace instructions

LYRAV5 is the primary headless pipeline on main. Read RESUME.md, memory/RESUME.md, decisions.md and AGENTS.md first. Preserve Cera Negra V3 originals. Keep Lyra's Soul 3.0.0 and local DSP. Use the splitter venv directly and existing scripts. No bare Python, inline PowerShell Python or dependency sync. Keep lyra-ui frozen and do not rebuild lyra.exe. Astra Studio is retired. Require approval for downloads, installations, remote listening, Colab L4/A100 jobs and LoRA training. No paid Cloud Run.

Follow all rules and skills defined in [AGENTS.md](./AGENTS.md) and [crates/lyra-composer/src/producer.md](./crates/lyra-composer/src/producer.md) on every turn without exception.

Key standing defaults:
- **Security:** Official sources only, SHA-256 + Authenticode + Windows Defender checks, explicit user approval before any download/install, and `scripts/pre-push-audit.ps1` (`gitleaks` = 0 leaks, zero hardcoded user paths) before any push.
- **Prompt Translation (`TL`):** Use the installed global `reframe` and `sharpen` skills (`~/.gemini/config/skills/{reframe,sharpen}/SKILL.md`) grounded in actual workspace files.
- **Strict Ownership Boundary:** **GPT-6.3 Astra** ALWAYS owns all audio listening, stem/instrument isolation, songwriting, mix judgment, and musical refinement. **Antigravity / Gemini** builds the Lyra app, REAPER/VST3 plumbing, tests, security audits, and `reframe`/`sharpen` prompt translation — NEVER compose music, isolate stems, or make musical listening calls yourself.
- **Music Pipeline:** Always enforce the permanent **Score First -> Real REAPER VST3 + Intact Natural Stem Phrases Second -> Measure Mastering Third** workflow (`op == "score"` in `studio.py` / `score_engine.py`). Never allow Python oscillator synthesis or `scipy.signal.resample` grain-chopping. Always deliver a verified 30s studio proof sketch before expanding to a full song.
- Keep the desktop frozen.
- **Verification:** Always verify actual rendered audio, `cargo test --workspace`, and `gitleaks` before reporting completion.
