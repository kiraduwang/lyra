# Lyra — Verified Dependencies & Checksums (`docs/VERIFIED.md`)

Verified on **2026-12-13** strictly from official publisher sources.

| Item | Official Source | Pinned Version | Verification Status |
|---|---|---|---|
| `gitleaks` | `https://github.com/gitleaks/gitleaks/releases/download/v8.30.1/gitleaks_8.30.1_windows_x64.zip` | `v8.30.1` | SHA-256 `d29144deff3a68aa93ced33dddf84b7fdc26070add4aa0f4513094c8332afc4e` matched official `gitleaks_8.30.1_checksums.txt`; Windows Defender: 0 threats. |
| `audio.cpp` | `https://github.com/0xShug0/audio.cpp/releases/download/v0.9.8/audio-v0.9.8-bin-windows-x64-cpu.zip` | `v0.9.8` | SHA-256 `0403af663094fb4d596d831b5fc99baa2282e838883459ed13df497d11628881` matched official GitHub release digest; Windows Defender: 0 threats; CLI smoke-tested. |
| `sfizz` VST3 | `https://github.com/sfztools/sfizz-ui/releases/download/1.2.3/sfizz-1.2.3-win64.exe` | `1.2.3` | SHA-256 `56f57dfe443018e947b82b8e2bf4c9d824a9c961ff2b8eb6c5e929030b71b937`; Windows Defender: 0 threats (unsigned OSS Inno Setup installer staged for user UAC install). |
| `audio-separator[cpu]` | `https://pypi.org/project/audio-separator/` (`nomadkaraoke/python-audio-separator`) | `0.49.0` | 87 dependencies pinned with SHA-256 hashes in `workers/stem-separator/uv.lock`; JSON-lines worker smoke-tested. |
| `gpui` + `gpui_platform` | `https://crates.io/crates/gpui` (`zed-industries/gpui`) | `0.3.0` | Locked in `Cargo.lock`; `cargo audit`: 0 vulnerabilities; D3D11 release window measured at 46.2 MB idle RAM. |
| `rusqlite` | `https://crates.io/crates/rusqlite` | `0.44.0` | Patched from `0.32.1` to resolve `RUSTSEC-2026-0459`; `cargo audit`: 0 vulnerabilities. |
| `twelvetake-reaper-mcp` | `https://pypi.org/project/twelvetake-reaper-mcp/` | `1.13.0` | Live `stdio` MCP `initialize` handshake verified (zero open sockets). |
| Google Colab GPU | Google AI Pro student plan (included compute units) | L4 / T4 | Zero credit-card overage risk; 50% monthly unit cap enforced in `lyra-backend` + `colab/lyra_gpu_worker.ipynb`. |
| `codex-cli` | OpenAI Codex CLI (pre-installed) | `0.177.3` | Used read-only for musical schema review & "El Día del Juicio" composition blueprint. |
