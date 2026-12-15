"""Only an explicit human decision can mark an eligible winner."""
import json
from pathlib import Path


def append_entry(path, *, run_id, manifest_path, verdict, rights_cleared, audio_path,
                 lora_path, seed, master_chain, metrics):
    if master_chain not in ("native", "reaper") or not isinstance(rights_cleared, bool):
        raise ValueError("invalid chain or rights flag")
    row = dict(run_id=run_id, manifest_path=str(manifest_path), verdict=verdict,
               rights_cleared=rights_cleared, audio_path=str(audio_path), lora_path=lora_path,
               seed=seed, master_chain=master_chain, metrics=metrics)
    if verdict == "winner":
        report = json.loads(Path(manifest_path).read_text(encoding="utf-8"))
        if report["verdict"] != "PASS" or report["run_id"] != run_id or not rights_cleared:
            raise ValueError("unverified winner")
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with Path(path).open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(row, allow_nan=False)+"\n")
