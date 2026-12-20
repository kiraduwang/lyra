"""Explicitly approved Stable Audio requests. No retries or cross-host redirects."""
import base64
import io
import os
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from urllib.parse import urlsplit

import requests
import soundfile as sf

_permission = ContextVar("stable_audio_permission", default=None)
API_ROOT = "https://api.stability.ai/v2beta/audio/"


@contextmanager
def remote_audio_permission(*, allow_remote=False):
    token = _permission.set(allow_remote is True and _permission.get() is not False)
    try:
        yield
    finally:
        _permission.reset(token)


def _require():
    if _permission.get() is not True:
        raise PermissionError("Explicit remote audio permission required")


def get_stable_audio_url():
    url = os.getenv("LYRA_STABLE_AUDIO_URL", "").strip().rstrip("/")
    parsed = urlsplit(url)
    local = parsed.hostname in {"localhost", "127.0.0.1", "::1"}
    if (not parsed.hostname or parsed.username is not None or parsed.query or parsed.fragment
            or "\\" in url or any(c.isspace() for c in url)
            or not (parsed.scheme == "https" or (parsed.scheme == "http" and local))):
        raise ValueError("LYRA_STABLE_AUDIO_URL must use HTTPS or local loopback HTTP")
    return url


def _headers():
    token = os.getenv("LYRA_STABLE_AUDIO_TOKEN")
    return {"Authorization": "Bearer " + token} if token else {}


def _request(method, url, **kwargs):
    _require()
    try:
        response = requests.request(method, url, allow_redirects=False, **kwargs)
    except requests.RequestException:
        raise RuntimeError("Stable Audio transport failed") from None
    if response.status_code != 200:
        raise RuntimeError(f"Stable Audio HTTP {response.status_code}")
    return response


def health_check():
    _require()
    info = _request("GET", get_stable_audio_url()+"/health", headers=_headers(), timeout=6).json()
    return {"ok": info.get("ok") is True and info.get("model") == "stable-audio-3-medium"}


def build_instrument_payload(prompt, *, init_audio=None, init_noise_level=0.55, seconds_total=30.0,
                             inpaint_start=None, inpaint_end=None, seed=42):
    if not prompt.strip() or not 0 <= init_noise_level <= 1 or not 0 < seconds_total <= 360:
        raise ValueError("Invalid prompt, noise level or duration")
    payload = dict(prompt=prompt, init_noise_level=init_noise_level, seconds_total=seconds_total, seed=seed)
    if init_audio is not None:
        path = Path(init_audio)
        if path.suffix.lower() == ".wav":
            data = path.read_bytes()
        else:
            from reference_dna import read_wav_stereo
            samples, rate = read_wav_stereo(path)
            buf = io.BytesIO()
            sf.write(buf, samples, rate, format="WAV", subtype="PCM_24")
            data = buf.getvalue()
        payload["init_audio"] = base64.b64encode(data).decode("ascii")
    if inpaint_start is not None or inpaint_end is not None:
        if (init_audio is None or inpaint_start is None or inpaint_end is None
                or not 0 <= inpaint_start < inpaint_end <= seconds_total):
            raise ValueError("Inpainting requires a guide and valid bounds")
        payload.update(inpaint_start=inpaint_start, inpaint_end=inpaint_end)
    return payload


def _save(out_wav, data, model):
    info = sf.info(io.BytesIO(data))
    if info.format not in {"WAV", "WAVEX"} or not info.frames:
        raise ValueError("Expected nonempty WAV output")
    path = Path(out_wav)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("xb") as stream:
        stream.write(data)
    return dict(wav_path=str(path), model=model, sample_rate=info.samplerate, duration_sec=info.duration)


def run_stable_audio_colab(out_wav, payload):
    _require()
    if Path(out_wav).exists():
        raise FileExistsError("Refusing to overwrite audio")
    response = _request("POST", get_stable_audio_url()+"/generate", json=payload,
                        headers=_headers(), timeout=600)
    return _save(out_wav, response.content, "stable-audio-3-medium")


def run_stable_audio_api(out_wav, payload):
    _require()
    if Path(out_wav).exists():
        raise FileExistsError("Refusing to overwrite audio")
    key = os.getenv("STABILITY_API_KEY")
    if not key:
        raise ValueError("STABILITY_API_KEY required")
    if not payload.get("init_audio") or "inpaint_start" in payload:
        raise ValueError("API audio-to-audio requires a guide without inpainting")
    endpoint = os.getenv("LYRA_STABLE_AUDIO_API_URL", API_ROOT+"stable-audio/audio-to-audio")
    if endpoint not in {API_ROOT+m+"/audio-to-audio" for m in ("stable-audio", "stable-audio-3")}:
        raise ValueError("Expected official Stability AI Stable Audio 3 endpoint")
    data = dict(model="stable-audio-3", prompt=payload["prompt"], output_format="wav",
                strength=payload["init_noise_level"], seed=payload["seed"])
    audio = base64.b64decode(payload["init_audio"], validate=True)
    response = _request("POST", endpoint, headers={"Authorization": "Bearer "+key},
                        files={"audio": ("guide.wav", audio, "audio/wav")}, data=data, timeout=600)
    return _save(out_wav, response.content, "stable-audio-3-large")
