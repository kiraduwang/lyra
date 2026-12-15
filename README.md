# LYRAV5

LYRAV5 is the primary headless pipeline on main. Read RESUME.md, memory/RESUME.md, decisions.md and AGENTS.md first. Preserve Cera Negra V3 originals. Keep Lyra's Soul 3.0.0 and local DSP. Use the splitter venv directly and existing scripts. No bare Python, inline PowerShell Python or dependency sync. Keep lyra-ui frozen and do not rebuild lyra.exe. Astra Studio is retired. Require approval for downloads, installations, remote listening, Colab L4/A100 jobs and LoRA training. No paid Cloud Run.

Start with [the resume](RESUME.md), [production memory](memory/RESUME.md), [decisions](decisions.md) and [agent rules](AGENTS.md).

With LYRA_PYTHON pointing to the existing splitter venv, check the version and run the offline suite from the repository root.

```powershell
& $env:LYRA_PYTHON scripts/lyra_hybrid_daw.py --version
.\scripts\verify-lyras-soul.ps1
```

Use native mastering with a −1.20 dBTP target. REAPER has indexed both TDR plugins, but its matched mastering print failed true peak. Keep the REAPER chain experimental.
