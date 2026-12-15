"""Colab-side Scout-16. Imported by the notebook after approved setup."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time

import numpy as np

from scout import dual_polarity_margin, pick_slots, unit


def update_centroids(queue, destination, embed):
    path = Path(destination)
    cache = {}
    if path.exists():
        with np.load(path, allow_pickle=False) as previous:
            cache = {key: previous[key] for key in previous.files}
    applied = set(cache.get("sha256", np.array([], dtype=str)).tolist())
    for row in queue:
        if row["sha256"] in applied or not row["rights_cleared"]:
            continue
        audio = Path(row["audio_path"])
        with audio.open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != row["sha256"]:
                raise ValueError("Centroid audio SHA-256 differs from the selection")
        polarity = row["polarity"]
        if polarity not in {"pos", "neg"} or not row["genre_lane"]:
            raise ValueError("Invalid centroid update")
        lane = row["genre_lane"]
        key = f"{lane}/sum_{polarity}"
        cache[key] = cache.get(key, 0) + unit(embed(audio))
        cache[f"{lane}/mu_{polarity}"] = unit(cache[key])
        applied.add(row["sha256"])
    cache["sha256"] = np.array(sorted(applied), dtype=str)
    with path.with_suffix(".tmp").open("wb") as stream:
        np.savez_compressed(stream, **cache)
    os.replace(path.with_suffix(".tmp"), path)
    return cache


def make_evaluators(song_repo, muq_eval_repo, python=sys.executable):
    import librosa
    import torch
    from muq import MuQMuLan
    from audiobox_aesthetics.infer import initialize_predictor
    from huggingface_hub import hf_hub_download
    from omegaconf import OmegaConf

    sys.path.insert(0, str(muq_eval_repo))
    from src.model import MusicQualityModel
    torch.cuda.get_device_properties(0)  # Evaluators are set up from a GPU notebook.
    # Keep the evaluators on Colab CPU so they can coexist with the GPU gateway.
    mulan = MuQMuLan.from_pretrained("OpenMuQ/MuQ-MuLan-large").eval().float()
    config = hf_hub_download("zhudi2825/MuQ-Eval-A1", "config.yaml")
    weights = hf_hub_download("zhudi2825/MuQ-Eval-A1", "model_state_dict.pt")
    muq_eval = MusicQualityModel(OmegaConf.load(config))
    muq_eval.load_state_dict(torch.load(weights, map_location="cpu", weights_only=True))
    muq_eval.eval().float()
    audiobox = initialize_predictor()

    @torch.inference_mode()
    def embed(path):
        wav, _ = librosa.load(path, sr=24000, dtype=np.float32)
        frames = [wav[i:i+240000] for i in range(0, len(wav), 240000)]
        return unit(np.mean([mulan(wavs=torch.from_numpy(frame)[None]).cpu().numpy()[0]
                             for frame in frames], axis=0))

    @torch.inference_mode()
    def evaluate(paths, deadline):
        folder = paths[0].parent
        listing = folder / "eval_list.txt"
        listing.write_text("\n".join(str(p) for p in paths) + "\n", encoding="utf-8")
        report = folder / "songeval"
        subprocess.run([str(python), "eval.py", "-i", str(listing), "-o", str(report), "--use_cpu", "True"],
                       cwd=song_repo, timeout=max(1, deadline-time.monotonic()), check=True)
        song_scores = json.loads((report/"result.json").read_text(encoding="utf-8"))
        rows = []
        for path in paths:
            if time.monotonic() >= deadline:
                raise TimeoutError("Scout budget expired")
            wav, sr = librosa.load(path, sr=24000, dtype=np.float32)
            excerpt = wav[:240000]
            excerpt = np.pad(excerpt, (0, max(0, 240000 - len(excerpt))))
            mi = muq_eval(torch.from_numpy(excerpt)[None])["MI"].item()
            quality = audiobox.forward([{"path": str(path)}])[0]["PQ"]
            song = song_scores[path.stem]
            chroma = librosa.feature.chroma_stft(y=wav, sr=sr)
            split = np.array_split(chroma, 4, axis=1)
            hook = max(cosine_or_zero(split[0].mean(1), group.mean(1)) for group in split[1:])
            rows.append(dict(id=path.stem, path=path, embedding=embed(path), mi=float(mi),
                             audiobox=float(quality), song=float(np.mean(list(song.values()))), hook=hook))
        return rows
    return embed, evaluate


def cosine_or_zero(a, b):
    norms = np.linalg.norm(a) * np.linalg.norm(b)
    return float(np.dot(a, b) / norms) if norms > 0 else 0.0


def score_candidates(rows, positive, negative):
    for row in rows:
        margin = dual_polarity_margin(row["embedding"], positive, negative)
        row["margin"] = margin
        row["score"] = (.35 * (margin + 1.35) / 2.7
                        + .25 * np.clip((row["mi"] - 1) / 4, 0, 1)
                        + .20 * np.clip((row["song"] - 1) / 4, 0, 1)
                        + .15 * np.clip(row["audiobox"] / 10, 0, 1)
                        + .05 * row["hook"])
        if not np.isfinite(row["score"]):
            raise ValueError("Non-finite scout score")
    return sorted(rows, key=lambda row: row["score"], reverse=True)


def run_scout(plan, root, centroids, submit, evaluate, deadline):
    """Two official eight-audio batches and one refinement job per selected take."""
    if (plan["scout_n"], plan["refine_top"]) != (16, 3):
        raise ValueError("Expected Scout-16 and refinement of three takes")
    lane = plan["genre_lane"]
    positive, negative = (centroids[f"{lane}/mu_{p}"] for p in ("pos", "neg"))
    root = Path(root)
    root.mkdir(parents=True, exist_ok=False)
    draft_dir = root / "drafts"
    refine_dir = root / "refined"
    draft_dir.mkdir()
    refine_dir.mkdir()
    payload = dict(plan["payload"], batch_size=8, inference_steps=12)
    paths = []
    for offset in (0, 8):
        batch = dict(payload, seed=payload["seed"] + offset, use_random_seed=False)
        paths.extend(submit(batch, draft_dir, deadline))
    if len(paths) != 16 or len({file_sha256(path) for path in paths}) != 16:
        raise RuntimeError("Expected sixteen distinct draft files")
    ranked = score_candidates(evaluate(paths, deadline), positive, negative)
    refined = []
    for row in ranked[:3]:
        request = dict(payload, batch_size=1, inference_steps=32, task_type="cover", thinking=False,
                       src_audio_path=str(row["path"]), audio_cover_strength=.5)
        request.pop("audio_code_string", None)
        refined.extend(submit(request, refine_dir, deadline))
    if len(refined) != 3 or len({file_sha256(path) for path in refined}) != 3:
        raise RuntimeError("Expected three distinct refinements")
    scored = score_candidates(evaluate(refined, deadline), positive, negative)
    return pick_slots(scored)


def file_sha256(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def submit_ace(payload, folder, deadline, *, url):
    import requests
    payload = dict(payload)
    for client_key, upstream_key in (("caption", "prompt"), ("duration", "audio_duration"),
                                     ("keyscale", "key_scale")):
        if client_key in payload:
            payload[upstream_key] = payload.pop(client_key)
    payload["audio_format"] = "wav"

    def post(route, body):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("Scout budget expired")
        response = requests.post(url + route, json=body, timeout=min(30, remaining))
        response.raise_for_status()
        return response.json()["data"]

    task = post("/release_task", payload)["task_id"]
    while True:
        result = post("/query_result", {"task_id_list": [task]})[0]
        if result["status"] == 1:
            records = result["result"]
            records = json.loads(records) if isinstance(records, str) else records
            break
        if result["status"] != 0:
            raise RuntimeError(f"ACE task {task} failed")
        time.sleep(1.5)
    paths = []
    for i, item in enumerate(records):
        file_ref = str(item.get("file") or item.get("file_path") or "")
        import re
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", str(task)):
            raise ValueError("Invalid ACE task ID")
        destination = folder / f"{task}_{i}.wav"
        source = Path(file_ref)
        if source.is_file():
            import shutil
            shutil.copyfile(source, destination)
        elif file_ref.startswith("/"):
            response = requests.get(url + file_ref, timeout=max(1, min(30, deadline-time.monotonic())))
            response.raise_for_status()
            destination.write_bytes(response.content)
        else:
            raise ValueError("Unexpected ACE audio path")
        paths.append(destination)
    return paths
