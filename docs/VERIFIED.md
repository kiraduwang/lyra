# Lyra — Verified Dependencies & Checksums (`docs/VERIFIED.md`)

Verified on **2026-12-13** from official publisher sources only.

| Item | Official Source | Pinned Version | Verification Status |
|---|---|---|---|
| `gitleaks` | `https://github.com/gitleaks/gitleaks/releases/download/v8.30.1/gitleaks_8.30.1_windows_x64.zip` | `v8.30.1` | SHA-256 `d29144deff3a68aa93ced33dddf84b7fdc26070add4aa0f4513094c8332afc4e` matched official `gitleaks_8.30.1_checksums.txt`; Windows Defender scan: 0 threats. |
| `rustc` / `cargo` | Official Rustup toolchain | `1.100.1` | Pre-installed & verified locally. |
| `uv` / `uvx` | `astral-sh/uv` | `0.13.15` | Pre-installed & verified locally. |
| `gpui` | `https://crates.io/crates/gpui` (`zed-industries/gpui`) | `0.3.0` | Verified on crates.io; locked in `Cargo.lock` + `cargo audit`. |
| `twelvetake-reaper-mcp` | `https://pypi.org/project/twelvetake-reaper-mcp/` (`TwelveTake-Studios/reaper-mcp`) | `1.13.0` | Pinned `==1.13.0`, `stdio` transport only. |
| `audio.cpp` | `https://github.com/0xShug0/audio.cpp` | Deferred to Phase 2 | Requires SHA-256 + Defender scan before download. |
| `audio-separator` | `https://pypi.org/project/audio-separator/` (`nomadkaraoke/python-audio-separator`) | Deferred to Phase 2 | Requires `uv.lock` + `models.lock.toml` SHA-256 before download. |
| Cloud Run L4 GPU | Google Cloud Run GPU docs | `--gpu=1 --gpu-type=nvidia-l4 --cpu=4 --memory=16Gi --no-gpu-zonal-redundancy --min-instances=0 --max-instances=1` | Non-zonal L4 GPU `$0.0001867/s` (~$0.67/hr) + 4 vCPU / 16 GiB RAM (~+$0.38/hr) = ~$1.05–$1.10/hr active + ~15 min idle tail; 3-layer kill switch included. |
| `codex-cli` | OpenAI Codex CLI (pre-installed) | `0.177.3` | Read-only diff/schema reviews only. |
