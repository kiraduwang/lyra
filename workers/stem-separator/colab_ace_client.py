"""Remote GPU REST Client for Official ACE-Step 1.5 (`acestep-api`) on Google Colab L4.

Supports all Setup B audio-conditioned workflows:
  - `lego` (Base / XL-Base): Generate a single instrument stem (drums, bass, strings, brass,
    guitar, etc.) conditioned directly on an existing ripped-stem skeleton (`src_audio`).
  - `cover`: Transform/re-skin an existing rough stem mix while preserving structure.
  - `repaint`: Seamlessly regenerate a specific time window (`repainting_start`..`repainting_end`).
  - `extract`: Isolate a specific instrument stem from mixed audio.
  - `text2music`: Standard text-to-music generation (fast GPU fallback).

Configure endpoint via `LYRA_ACE_URL` (e.g. `https://<tunnel>.trycloudflare.com` or `http://127.0.0.1:8001`).
Zero hardcoded URLs or credentials.
"""
from __future__ import annotations

import base64
import hashlib
from contextlib import contextmanager
from contextvars import ContextVar
from lora_client import load_lora as _load_lora, get_lora_status as _get_lora_status, prepend_trigger

_remote_gpu_allowed = ContextVar("remote_gpu_allowed", default=True)


@contextmanager
def remote_gpu_permission(*, allow_remote_gpu):
    token = _remote_gpu_allowed.set(_remote_gpu_allowed.get() and allow_remote_gpu)
    try:
        yield
    finally:
        _remote_gpu_allowed.reset(token)


def require_remote_gpu():
    if not _remote_gpu_allowed.get():
        raise PermissionError("Remote GPU is locked during local revision")


def load_lora(*args, **kwargs):
    require_remote_gpu()
    return _load_lora(*args, **kwargs)


def get_lora_status(*args, **kwargs):
    require_remote_gpu()
    return _get_lora_status(*args, **kwargs)

import json
import os
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

LEGO_TRACKS: frozenset[str] = frozenset(
    {
        "vocals",
        "backing_vocals",
        "drums",
        "bass",
        "guitar",
        "keyboard",
        "percussion",
        "strings",
        "synth",
        "fx",
        "brass",
        "woodwinds",
    }
)


def get_ace_url(base_url: str | None = None) -> str:
    require_remote_gpu()
    url = (base_url or os.environ.get("LYRA_ACE_URL") or "").strip().rstrip("/")
    if not url:
        raise ValueError(
            "LYRA_ACE_URL is not set. Start the Colab L4 ACE-Step 1.5 server and set "
            "$env:LYRA_ACE_URL = 'https://<your-tunnel-url>' (or pass base_url)."
        )
    low = url.lower()
    is_https = low.startswith("https://")
    is_local_http = low.startswith("http://127.0.0.1") or low.startswith("http://localhost")
    if not (is_https or is_local_http):
        raise ValueError(
            f"Refusing insecure remote HTTP URL {url!r}. Use https:// (or localhost http:// for local testing)."
        )
    return url


def get_ace_token(api_token: str | None = None) -> str | None:
    tok = (api_token if api_token is not None else os.environ.get("LYRA_ACE_TOKEN") or "").strip()
    return tok or None


def _auth_headers(api_token: str | None = None) -> dict[str, str]:
    headers = {"User-Agent": "Lyra-SetupB/1.0"}
    tok = get_ace_token(api_token)
    if tok:
        headers["Authorization"] = f"Bearer {tok}"
    return headers


def _http_json(
    url: str,
    payload: dict[str, Any] | None = None,
    timeout_secs: int = 300,
    headers: dict[str, str] | None = None,
) -> tuple[int, bytes, dict[str, str]]:
    require_remote_gpu()
    req_headers = {"Accept": "application/json"}
    if headers:
        req_headers.update(headers)
    data = None
    method = "GET"
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        req_headers["Content-Type"] = "application/json"
        method = "POST"
    req = urllib.request.Request(url, data=data, headers=req_headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout_secs) as resp:
            return (resp.status, resp.read(), dict(resp.headers.items()))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"ACE-Step 1.5 API HTTP {exc.code} at {url}: {body[:400]}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Cannot reach ACE-Step 1.5 API at {url}: {exc.reason}") from exc


def health_check(
    base_url: str | None = None,
    timeout_secs: int = 15,
    api_token: str | None = None,
) -> dict[str, Any]:
    """Verify the remote Colab L4 ACE-Step 1.5 API server is reachable."""
    root = get_ace_url(base_url)
    hdrs = _auth_headers(api_token)
    for path in ("/health", "/v1/health", "/"):
        try:
            status, body, _ = _http_json(
                f"{root}{path}", payload=None, timeout_secs=timeout_secs, headers=hdrs
            )
            if 200 <= status < 300:
                try:
                    parsed = json.loads(body.decode("utf-8", errors="replace"))
                except Exception:
                    parsed = {"raw": body.decode("utf-8", errors="replace")[:200]}
                return {"ok": True, "url": f"{root}{path}", "status": status, "info": parsed, "backend": parsed.get("backend") if isinstance(parsed, dict) else None}
        except RuntimeError:
            continue
    return {"ok": False, "url": root, "status": 0, "info": "No health endpoint responded 2xx"}


def _encode_audio_b64(wav_path: Path) -> str:
    p = Path(wav_path).resolve(strict=True)
    return base64.b64encode(p.read_bytes()).decode("ascii")


def build_task_payload(
    task_type: str,
    caption: str,
    *,
    lyrics: str = "[Instrumental]",
    bpm: float | None = None,
    keyscale: str | None = None,
    duration: float | None = None,
    seed: int = 42,
    src_audio: Path | None = None,
    reference_audio: Path | None = None,
    model_name: str | None = None,
    audio_cover_strength: float = 0.75,
    repainting_start: float = 0.0,
    repainting_end: float = -1.0,
    lego_track: str | None = None,
    instruction: str | None = None,
    audio_codes: str | None = None,
    batch_size: int = 1,
) -> dict[str, Any]:
    """Build a normalized ACE-Step 1.5 generation payload for any supported task_type."""
    task = task_type.strip().lower()
    if task not in ("text2music", "cover", "repaint", "lego", "extract", "complete"):
        raise ValueError(f"Unsupported ACE-Step 1.5 task_type: {task_type!r}")

    payload: dict[str, Any] = {
        "task_type": task,
        "caption": caption,
        "lyrics": lyrics,
        "seed": int(seed),
    }
    if type(batch_size) is not int or not 1 <= batch_size <= 8:
        raise ValueError("ACE batch size must be 1–8")
    if batch_size != 1:
        payload["batch_size"] = batch_size
    if audio_codes is not None:
        if not audio_codes.strip() or len(audio_codes) > 1_000_000:
            raise ValueError("Invalid ACE audio codes")
        payload.update(audio_code_string=audio_codes, thinking=False)
    if bpm is not None:
        payload["bpm"] = round(float(bpm), 2)
    if keyscale:
        payload["keyscale"] = str(keyscale)
    if duration is not None:
        payload["duration"] = round(float(duration), 2)
    if model_name:
        payload["model"] = str(model_name).strip()
    if reference_audio is not None and Path(reference_audio).is_file():
        payload["reference_audio_b64"] = _encode_audio_b64(reference_audio)
        payload["reference_audio_name"] = Path(reference_audio).name

    if task in ("cover", "repaint", "lego", "extract", "complete"):
        if src_audio is None:
            raise ValueError(f"task_type={task!r} requires src_audio (your chopped stem skeleton).")
        payload["src_audio_b64"] = _encode_audio_b64(src_audio)
        payload["src_audio_name"] = Path(src_audio).name

    if task == "cover":
        payload["audio_cover_strength"] = float(max(0.0, min(1.0, audio_cover_strength)))
    elif task == "repaint":
        payload["repainting_start"] = float(repainting_start)
        payload["repainting_end"] = float(repainting_end)
        payload["chunk_mask_mode"] = "explicit"
    elif task == "complete":
        payload["instruction"] = instruction or "Complete the input track with accompaniment:"
        payload["thinking"] = False
    elif task == "lego":
        payload["thinking"] = False
        if lego_track:
            tr = lego_track.strip().lower()
            if tr not in LEGO_TRACKS:
                raise ValueError(f"Unknown lego_track {lego_track!r}; expected one of {sorted(LEGO_TRACKS)}")
            payload["instruction"] = instruction or f"Generate the {tr} track based on the audio context:"
            payload["track_name"] = tr
        elif instruction:
            payload["instruction"] = instruction
        else:
            raise ValueError("task_type='lego' requires lego_track (e.g. 'drums', 'bass', 'strings') or instruction.")
        payload["repainting_start"] = float(repainting_start)
        payload["repainting_end"] = float(repainting_end)
    elif task == "extract":
        if lego_track:
            tr = lego_track.strip().lower()
            payload["instruction"] = instruction or f"Extract the {tr} track from the audio:"
            payload["track_name"] = tr
        elif instruction:
            payload["instruction"] = instruction
        else:
            raise ValueError("task_type='extract' requires lego_track or instruction.")

    if task == "repaint":
        identity = [hashlib.sha256(base64.b64decode(payload["src_audio_b64"])).hexdigest(),
                    payload["repainting_start"], payload["repainting_end"], payload["seed"],
                    payload.get("model", ""), payload["caption"]]
        payload["idempotency_key"] = hashlib.sha256(json.dumps(identity, separators=(",", ":")).encode()).hexdigest()
    return payload


def run_ace_task(
    out_wav: Path,
    payload: dict[str, Any],
    base_url: str | None = None,
    endpoint: str = "/release_task",
    timeout_secs: int = 360,
    api_token: str | None = None,
) -> dict[str, Any]:
    """Submit a task to the remote ACE-Step 1.5 API and write returned audio to `out_wav`."""
    root = get_ace_url(base_url)
    url = f"{root}{endpoint if endpoint.startswith('/') else '/' + endpoint}"
    hdrs = _auth_headers(api_token)
    status, body, headers = _http_json(url, payload=payload, timeout_secs=timeout_secs, headers=hdrs)
    out_wav.parent.mkdir(parents=True, exist_ok=True)

    ctype = (headers.get("Content-Type") or headers.get("content-type") or "").lower()
    if "audio/" in ctype or body[:4] == b"RIFF":
        out_wav.write_bytes(body)
        return {"wav": str(out_wav), "status": status, "task_type": payload.get("task_type"), "bytes": len(body)}

    parsed = json.loads(body.decode("utf-8", errors="replace"))
    audio_b64 = parsed.get("audio_b64") or (parsed.get("data") or {}).get("audio_b64")
    if audio_b64:
        raw = base64.b64decode(audio_b64)
        out_wav.write_bytes(raw)
        return {"wav": str(out_wav), "status": status, "task_type": payload.get("task_type"), "bytes": len(raw), "meta": parsed}

    audio_url = parsed.get("audio_url") or (parsed.get("data") or {}).get("audio_url")
    if audio_url:
        dl_url = audio_url if str(audio_url).startswith("http") else f"{root}/{str(audio_url).lstrip('/')}"
        _, raw_audio, _ = _http_json(dl_url, payload=None, timeout_secs=timeout_secs, headers=hdrs)
        out_wav.write_bytes(raw_audio)
        return {"wav": str(out_wav), "status": status, "task_type": payload.get("task_type"), "bytes": len(raw_audio), "meta": parsed}

    raise RuntimeError(f"ACE-Step 1.5 API response did not include audio payload or audio_url: {str(parsed)[:400]}")


def generate_lego_stem(
    src_skeleton_wav: Path,
    lego_track: str,
    caption: str,
    out_wav: Path,
    *,
    bpm: float,
    keyscale: str,
    seed: int = 42,
    base_url: str | None = None,
    endpoint: str = "/lyra_generate",
    api_token: str | None = None,
) -> dict[str, Any]:
    """Generate a single audio-conditioned instrument stem locked to `src_skeleton_wav`."""
    payload = build_task_payload(
        "lego",
        caption=caption,
        lyrics="[Instrumental]",
        bpm=bpm,
        keyscale=keyscale,
        seed=seed,
        src_audio=src_skeleton_wav,
        lego_track=lego_track,
    )
    return run_ace_task(
        out_wav=out_wav,
        payload=payload,
        base_url=base_url,
        endpoint=endpoint,
        api_token=api_token,
    )


def run_ace_task_async(
    out_wav: Path,
    payload: dict[str, Any],
    base_url: str | None = None,
    timeout_secs: int = 420,
    poll_interval_secs: float = 2.0,
    api_token: str | None = None,
) -> dict[str, Any]:
    """Submit via /lyra_submit and poll /lyra_poll/{task_id} (immune to Cloudflare 100s timeout)."""
    import time

    root = get_ace_url(base_url)
    hdrs = _auth_headers(api_token)
    repaint = payload.get("task_type") == "repaint"
    if repaint and not payload.get("idempotency_key"):
        raise ValueError("repaint requires idempotency key")
    max_retries = 2 if repaint else 0
    for attempt in range(max_retries + 1):
        try:
            _, sub_body, _ = _http_json(f"{root}/lyra_submit", payload=payload, timeout_secs=60, headers=hdrs)
            break
        except (RuntimeError, TimeoutError) as exc:
            if not repaint and "HTTP 404" in str(exc):
                return run_ace_task(out_wav=out_wav, payload=payload, base_url=base_url,
                                    endpoint="/lyra_generate", timeout_secs=timeout_secs, api_token=api_token)
            if attempt == max_retries or "HTTP 4" in str(exc):
                raise
    if repaint:
        timeout_secs = min(timeout_secs, 300)
    sub_j = json.loads(sub_body.decode("utf-8", errors="replace"))
    task_id = sub_j.get("task_id")
    if not task_id:
        raise RuntimeError(f"/lyra_submit did not return task_id: {str(sub_j)[:300]}")

    deadline = time.time() + timeout_secs
    while time.time() < deadline:
        status, body, headers = _http_json(
            f"{root}/lyra_poll/{task_id}", payload=None, timeout_secs=min(60, max(.01, deadline-time.time())), headers=hdrs
        )
        ctype = (headers.get("Content-Type") or headers.get("content-type") or "").lower()
        if "audio/" in ctype or body[:4] == b"RIFF":
            out_wav.parent.mkdir(parents=True, exist_ok=True)
            out_wav.write_bytes(body)
            return {
                "wav": str(out_wav),
                "status": status,
                "task_type": payload.get("task_type"),
                "task_id": task_id,
                "bytes": len(body),
            }
        time.sleep(poll_interval_secs)
    raise RuntimeError(f"ACE-Step async task {task_id} timed out after {timeout_secs}s")
