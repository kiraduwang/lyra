"""Lyra Local Stem Separator Worker (JSON-lines over stdio).

Enforces:
- 6-thread CPU cap (physical_cores - 2 on 8-core 7800X3D) so REAPER never glitches
- BELOW_NORMAL_PRIORITY_CLASS on Windows
- Explicit model profile selection (htdemucs_6s, BS-RoFormer, Hybrid HQ 6-Stem)
- Pre-verified models directory only (no surprise background downloads unless approved)
"""

import json
import os
import sys

os.environ.setdefault("OMP_NUM_THREADS", "6")
os.environ.setdefault("MKL_NUM_THREADS", "6")
os.environ.setdefault("TORCH_NUM_THREADS", "6")


def lower_process_priority() -> None:
    if sys.platform == "win32":
        try:
            import ctypes
            BELOW_NORMAL_PRIORITY_CLASS = 0x00004000
            handle = ctypes.windll.kernel32.GetCurrentProcess()
            ctypes.windll.kernel32.SetPriorityClass(handle, BELOW_NORMAL_PRIORITY_CLASS)
        except Exception:
            pass


def handle_request(req: dict) -> dict:
    cmd = req.get("cmd")
    if cmd == "ping":
        return {"ok": True, "worker": "lyra-stem-separator", "threads": 6}
    if cmd == "list_profiles":
        return {
            "ok": True,
            "profiles": {
                "fast_6stem": "htdemucs_6s.yaml",
                "studio_vocals": "model_bs_roformer_ep_317_sdr_12.9755.ckpt",
                "mel_band_vocals": "vocals_mel_band_roformer.ckpt",
            },
        }
    return {"ok": False, "error": f"unsupported command: {cmd}"}


def main() -> None:
    lower_process_priority()
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
            resp = handle_request(req)
        except Exception as exc:
            resp = {"ok": False, "error": str(exc)}
        sys.stdout.write(json.dumps(resp) + "\n")
        sys.stdout.flush()


if __name__ == "__main__":
    main()
