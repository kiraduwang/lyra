"""Only an explicit human decision can mark an eligible winner."""
import json
from collections import Counter, deque
from pathlib import Path
from typing import Any

REJECTION_REASONS = ("robotic", "off_groove", "weak_hook", "muddy_mix")
_AVOID = {
    "robotic": "Avoid quantized robotic MIDI feel; use human micro-timing pocket and dynamic phrasing",
    "off_groove": "Avoid loose drifting groove; lock transients tightly to the bar grid",
    "weak_hook": "Avoid meandering filler melodies; commit to one memorable repeating hook motif",
    "muddy_mix": "Avoid muddy low-mid buildup (200-450 Hz); keep sub mono below 140 Hz and carve clean spectral separation",
}


def _rows(path):
    if not path.is_file():
        return
    with path.open("rb") as stream:
        for line in stream:
            try:
                row = json.loads(line)
            except (ValueError, UnicodeError):
                continue
            if isinstance(row, dict):
                yield row


def summarize_taste_profile(ledger: Path | str, *, max_recent: int = 50) -> dict[str, Any]:
    tags, keys, reasons = Counter(), Counter(), Counter()
    approved = rejected = 0
    for row in deque(_rows(Path(ledger)), maxlen=max(0, max_recent)):
        if row.get("verdict") in ("hook_approved", "winner"):
            approved += 1
            key = row.get("key")
            if isinstance(key, str) and key.strip():
                keys[key.strip()] += 1
            signature = row.get("sound_signature")
            if isinstance(signature, dict):
                master = signature.get("master")
                traits = signature.get("prompt_tags") or (master.get("prompt_tags") if isinstance(master, dict) else None)
                if isinstance(traits, list):
                    tags.update(t.strip() for t in traits if isinstance(t, str) and t.strip())
        elif row.get("verdict") in ("hook_rejected", "rejected"):
            rejected += 1
            reason = row.get("rejection_reason")
            if reason in REJECTION_REASONS:
                reasons[reason] += 1
    return dict(approved_count=approved, rejected_count=rejected,
                preferred_tags=[tag for tag, _ in tags.most_common(8)],
                preferred_keys=[key for key, _ in keys.most_common(3)],
                rejection_counts=dict(reasons), avoid_rules=[_AVOID[r] for r, _ in reasons.most_common()])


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


def auto_record_selection(winner_run, runner_up_runs, genre_lane, knob_arm, rights_cleared=True,
                          *, export_dir=None):
    """Record an explicit selection from immutable run manifests."""
    import hashlib
    import os
    from tempfile import NamedTemporaryFile

    root = Path(export_dir) if export_dir else Path(__file__).resolve().parents[2] / "exports"
    root.mkdir(parents=True, exist_ok=True)
    ledger = root / "taste_ledger.jsonl"
    queue = root / "pending_centroid_updates.json"
    lock = root / ".selection.lock"
    lock.mkdir()
    try:
        old = [json.loads(line) for line in ledger.read_text(encoding="utf-8").splitlines()
               if line.strip()] if ledger.exists() else []
        pending = json.loads(queue.read_text(encoding="utf-8")) if queue.exists() else []
        seen = {row.get("sha256") for row in old}
        queued = {row.get("sha256") for row in pending}
        rows = []
        # A failed presence gate may leave the entire batch rejected.
        manifests = list(runner_up_runs) if winner_run is None else [winner_run, *runner_up_runs]
        for manifest in manifests:
            manifest = Path(manifest).resolve()
            run = json.loads(manifest.read_text(encoding="utf-8"))
            audio = Path(run["audio_path"]).resolve()
            if manifest != root.resolve() / "runs" / run["run_id"] / "manifest.json":
                raise ValueError("Expected a Lyra run manifest")
            if not audio.is_relative_to(manifest.parent):
                raise ValueError("Expected audio in the immutable run folder")
            winner = winner_run is not None and manifest == Path(winner_run).resolve()
            if winner and run["verdict"] != "PASS":
                raise ValueError("Winner must pass PEP")
            with audio.open("rb") as stream:
                sha = hashlib.file_digest(stream, "sha256").hexdigest()
            if sha in seen:
                continue
            seen.add(sha)
            rows.append(dict(run_id=run["run_id"], manifest_path=str(manifest), audio_path=str(audio),
                             verdict="winner" if winner else "rejected", sha256=sha,
                             genre_lane=genre_lane, knob_arm=run.get("knob_arm") or knob_arm,
                             rights_cleared=bool(rights_cleared)))
        updates = [dict(row, polarity="pos" if row["verdict"] == "winner" else "neg")
                   for row in rows if row["rights_cleared"] and row["sha256"] not in queued]
        if updates:
            with NamedTemporaryFile(dir=root, mode="w", encoding="utf-8", delete=False) as stream:
                json.dump(pending + updates, stream, allow_nan=False)
            os.replace(stream.name, queue)
        if rows:
            with ledger.open("a", encoding="utf-8") as stream:
                stream.writelines(json.dumps(row, allow_nan=False) + "\n" for row in rows)
        return rows
    finally:
        lock.rmdir()


def harvest_golden_bars(wav_path, start_bar, end_bar, bpm, out_dir, beats_per_bar=4.0):
    import hashlib
    import math
    import soundfile as sf
    from io import BytesIO

    if type(start_bar) is not int or type(end_bar) is not int or not 0 <= start_bar < end_bar:
        raise ValueError("Use zero-based half-open bars")
    if not math.isfinite(bpm) or bpm <= 0:
        raise ValueError("Invalid BPM")
    if not math.isfinite(beats_per_bar) or beats_per_bar <= 0:
        raise ValueError("Invalid beats_per_bar")
    with sf.SoundFile(wav_path) as src:
        start, end = (round(bar * float(beats_per_bar) * 60.0 / bpm * src.samplerate) for bar in (start_bar, end_bar))
        if not 0 <= start < end <= len(src):
            raise ValueError("Bar range exceeds audio")
        src.seek(start)
        data = src.read(end - start, dtype="float64", always_2d=True)
        buffer = BytesIO()
        sf.write(buffer, data, src.samplerate, format="WAV", subtype="DOUBLE")
    raw = buffer.getvalue()
    digest = hashlib.sha256(raw).hexdigest()
    path = Path(out_dir) / (digest + ".wav")
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with path.open("xb") as stream:
            stream.write(raw)
    except FileExistsError:
        if path.read_bytes() != raw:
            raise ValueError("Existing vault file differs")
    return path


def record_hook_approval(run_dir, ledger):
    """A hook approval conveys neither dataset rights nor a winner selection."""
    folder = Path(run_dir)
    graph = json.loads((folder/"session_graph.json").read_text(encoding="utf8"))
    if graph.get("hook_approved_by_human") is not True:
        return False
    return _record_hook(folder, Path(ledger), graph)


def record_hook_rejection(run_dir: Path | str, ledger: Path | str, reason: str) -> bool:
    if reason not in REJECTION_REASONS:
        raise ValueError(f"Expected one of {REJECTION_REASONS}")
    folder = Path(run_dir)
    session = folder / "session_graph.json"
    graph = json.loads(session.read_text(encoding="utf8")) if session.is_file() else {}
    return _record_hook(folder, Path(ledger), graph, reason)


def _record_hook(folder, ledger, graph, reason=None):
    manifest = folder/"run_manifest_v8.json"
    run = json.loads(manifest.read_text(encoding="utf8"))
    verification = run.get("verification", {})
    audio = folder/(run.get("artifacts", {}).get("preview_wav") or "preview_v8.wav")
    signature = run.get("sound_signature") or verification.get("audio_metrics", {}).get("sound_signature")
    if not signature and reason is None and audio.is_file():
        from decode_engine_v8 import _load, sound_signature
        signature = sound_signature(_load(audio))
    row = dict(run_id=folder.name, manifest_path=str(manifest.resolve()),
               verdict="hook_rejected" if reason else "hook_approved",
               rights_cleared=False, title=run.get("title") or graph.get("title"),
               score=verification.get("overall_score", run.get("score", run.get("overall_score"))),
               key=graph.get("keyscale") or graph.get("key") or run.get("key") or run.get("keyscale"),
               meter=graph.get("timesignature") or graph.get("meter") or run.get("meter") or run.get("timesignature"),
               sound_signature=signature or graph.get("sound_signature"))
    if reason:
        row["rejection_reason"] = reason
    ledger.parent.mkdir(parents=True, exist_ok=True)
    lock = ledger.parent / ".selection.lock"
    lock.mkdir()
    try:
        fields = ("manifest_path", "verdict", "rejection_reason")
        if any(all(prior.get(k) == row.get(k) for k in fields) for prior in _rows(ledger)):
            return False
        with ledger.open("a+b") as stream:
            if stream.tell():
                stream.seek(-1, 2)
                if stream.read(1) != b"\n":
                    stream.write(b"\n")
            stream.write((json.dumps(row, allow_nan=False) + "\n").encode("utf8"))
        return True
    finally:
        lock.rmdir()
