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


def separate(src,folder):
    from pathlib import Path
    import hashlib
    import torch
    from audio_separator.separator import Separator
    models=Path(os.environ["LYRA_MODELS"])
    weights=models/"5c90dfd2-34c22ccb.th"
    if hashlib.sha256(weights.read_bytes()).hexdigest()!="34c22ccb381c6f9fdbf324f04e1e2fe21aaaf293f5ded163a162697ff9a02ddd":
        raise ValueError("Unverified separator weights")
    torch.set_num_threads(6)
    class LocalSeparator(Separator):
        def download_file_if_not_exists(self, url, output_path, verify_checksum=False):
            # Missing metadata or weights must never trigger network access or cache deletion.
            if not Path(output_path).is_file():
                raise FileNotFoundError(output_path)
            if verify_checksum and not self.verify_model_file_checksum(output_path):
                raise ValueError("Unverified cached separator file")

    sep=LocalSeparator(model_file_dir=str(models),output_dir=str(folder),output_format="WAV",log_level=40)
    sep.load_model(model_filename="htdemucs_6s.yaml")
    paths=sep.separate(str(src))
    result=[]
    for name in ("Vocals","Guitar","Bass","Drums","Piano","Other"):
        f=next(Path(p) for p in paths if "("+name+")" in Path(p).name)
        f=Path(folder)/f.name
        dest=Path(folder)/(name+".wav")
        f.rename(dest)
        result.append(dest)
    worker_dir = str(Path(__file__).resolve().parent)
    if worker_dir not in sys.path:
        sys.path.insert(0, worker_dir)
    from stem_cleaner import clean_stem_dir

    clean_stem_dir(Path(folder))
    return result


def handle_request(req: dict) -> dict:
    cmd = req.get("cmd")
    if cmd == "split":
        from studio import main
        return {"ok":True,"session":main({"op":"split","paths":[req["path"]],"out":req["out"],"title":"Isolated stems"})}
    if cmd == "ping":
        return {"ok": True, "worker": "lyra-stem-separator", "threads": 6}
    if cmd == "list_profiles":
        return {
            "ok": True,
            "profiles": {
                "fast_6stem": "htdemucs_6s.yaml",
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
