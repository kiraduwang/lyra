"""Explicitly approved Google Lyria 4 (`v1beta/interactions`) client & 0-CU Blueprint builder.

Enforces:
- Pinned `v1beta/interactions` endpoint with 300s timeout and no cross-host redirects
- Strict fail-closed `remote_lyria_permission(allow_remote=True)` gate ($0 until approved)
- Uncompressed 48 kHz WAV output (`response_format={"type": "audio", "mime_type": "audio/wav"}`)
- Automatic instrumental-only bed builder from 6-stem `Decode` (excludes `Vocals.wav` to avoid PROHIBITED_CONTENT)
- Multi-turn branching via `previous_interaction_id` (`store=True`)
- Zero unsupported fields (`system_instruction`, `thinking_config` forbidden)
"""

from __future__ import annotations

import base64
import io
import json
import os
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from typing import Any

import numpy as np
import requests
import soundfile as sf

_permission: ContextVar[bool | None] = ContextVar("lyria_4_permission", default=None)
LYRIA_4_ENDPOINT = "https://generativelanguage.googleapis.com/v1beta/interactions"
INSTRUMENTAL_ROLES = ("Drums", "Bass", "Guitar", "Piano", "Other")
MIN_REF_SEC = 3.0
MAX_REF_SEC = 307.0


@contextmanager
def remote_lyria_permission(*, allow_remote: bool = False):
    token = _permission.set(allow_remote is True and _permission.get() is not False)
    try:
        yield
    finally:
        _permission.reset(token)


def _require_permission() -> None:
    if _permission.get() is not True:
        raise PermissionError("Explicit remote Lyria 4 API permission required ($0.10/call)")


def build_instrumental_only_bed(stems_dir: Path | str, out_wav: Path | str) -> Path:
    """Sum the 5 instrumental stems (Drums, Bass, Guitar, Piano, Other) excluding Vocals.wav."""
    sdir = Path(stems_dir)
    if (sdir / "stems").is_dir():
        sdir = sdir / "stems"
    layers: list[np.ndarray] = []
    sr_out: int | None = None
    for role in INSTRUMENTAL_ROLES:
        p = sdir / f"{role}.wav"
        if not p.is_file():
            continue
        x, sr = sf.read(p, dtype="float32", always_2d=True)
        if x.size == 0:
            continue
        if sr_out is None:
            sr_out = sr
        elif sr != sr_out:
            raise ValueError(f"Sample rate mismatch on {p.name}: {sr} != {sr_out}")
        layers.append(x)
    if not layers or sr_out is None:
        raise FileNotFoundError(f"No instrumental stems found in {sdir}")
    n = min(len(a) for a in layers)
    mix = sum(a[:n] for a in layers)
    peak = float(np.max(np.abs(mix)))
    if peak > 0.89:
        mix = mix * (0.89 / peak)
    out = Path(out_wav)
    out.parent.mkdir(parents=True, exist_ok=True)
    sf.write(out, mix.astype(np.float32), sr_out, subtype="PCM_24")
    return out


def _stem_weakness(role, metrics):
    """Rank deviations in units of a typical production correction."""
    bands = metrics.get("spectral_tilt") or {}
    if not isinstance(bands, dict):
        bands = {}
    issues = []

    def check(value, threshold, scale, fix):
        if isinstance(value, (float, int)) and np.isfinite(value):
            severity = (value - threshold) / scale
            if severity > 0:
                issues.append((severity, fix))

    if role == "Bass":
        check(metrics.get("low_mono_corr"), .90, -.10, "Center the unstable low end below 140 Hz")
        check(bands.get("low"), .30, -.10, "Restore weight to the thin bass fundamental")
    elif role == "Drums":
        check(metrics.get("crest_db"), 16, 3, "Tame high crest peaks and restore drum body and punch")
        check(metrics.get("rms_dbfs"), -24, -6, "Bring up weak drum hits without flattening accents")
        check(bands.get("low"), .08, -.04, "Strengthen the kick attack and low-end punch")
    else:
        check(bands.get("mid"), .75, .10, "Carve muddy midrange buildup around 200-450 Hz")
        check(bands.get("high"), .05, -.025, "Brighten dull attacks with natural upper harmonics")
        check(metrics.get("side_mid"), .65, .20, "Narrow excessive stereo spread for a clearer center")
    if not issues:
        return 0, "No clear measured outlier. Refine the phrasing subtly"
    return sum(weight for weight, _ in issues), ". ".join(fix for _, fix in issues)


def suggest_single_stem_edit(decoded_manifest: dict[str, Any], *, user_goal: str = "") -> dict[str, Any]:
    """Build a local follow-up prompt for use with the previous_interaction_id."""
    signature = decoded_manifest.get("sound_signature") or {}
    stems = signature.get("stems") or signature
    master = signature.get("master") or stems.get("Mix") or signature
    roles = [r for r in (*INSTRUMENTAL_ROLES, "Lead") if isinstance(stems.get(r), dict) and stems[r]]
    if roles:
        candidates = {r: _stem_weakness(r, stems[r]) for r in roles}
        source = "stem"
    else:
        candidates = {r: _stem_weakness(r, master) for r in ("Drums", "Bass", "Other")}
        source = "master estimate"
    role = max(candidates, key=lambda r: candidates[r][0])
    diagnosis = f"{role} ({source}): {candidates[role][1]}."
    goal = f" Apply this goal only within that stem: {user_goal.strip()}." if user_goal.strip() else ""
    prompt = (f"Continue the previous interaction. Modify ONLY the {role} stem. {diagnosis}{goal} "
              "Keep tempo, key, groove, arrangement and all other stems unchanged, including vocals.")
    return dict(weakest_role=role, diagnosis=diagnosis, edit_prompt=prompt)


def build_lyria_blueprint(
    decoded: dict[str, Any] | None = None,
    *,
    user_prompt: str = "",
    bpm: float | None = None,
    key: str | None = None,
    meter: str | None = None,
    taste_profile: dict[str, Any] | None = None,
) -> str:
    """Generate a 0-CU, filter-safe, timestamped Lyria 4 / Flow Music producer blueprint."""
    d = decoded or {}
    eff_bpm = round(float(bpm or d.get("bpm") or 120.0), 1)
    eff_key = str(key or d.get("key") or "B Minor")
    eff_meter = str(meter or d.get("meter") or "4/4")
    chords = [c for c in (d.get("bar_chords") or [])[:8] if isinstance(c, str)]
    chord_str = " -> ".join(chords) if chords else f"{eff_key} modal progression"

    sig = (d.get("sound_signature") or {}).get("master") or d.get("sound_signature") or {}
    tags = sig.get("prompt_tags") or ["focused center", "deep bass", "dynamic transients"]
    crest = sig.get("crest_db")
    side_mid = sig.get("side_mid")
    dyn_note = (
        f"crushed tight club dynamics (~{crest:.1f} dB crest)"
        if isinstance(crest, (int, float)) and crest <= 12.5
        else "punchy dynamic headroom with crisp transient snap"
    )
    width_note = (
        f"wide stereo upper mids (side/mid ~{side_mid:.2f})"
        if isinstance(side_mid, (int, float)) and side_mid >= 0.30
        else "tight, focused stereo image"
    )
    brief = user_prompt.strip() or "Original studio-grade instrumental production with live grit and clear hooks"

    lines = [
        f"Instrumental only, no vocals. {eff_bpm} BPM, {eff_meter}, {eff_key}.",
        f"Creative Direction: {brief}",
        f"Harmonic Movement: {chord_str} (original melody and phrasing, no copyrighted melodies).",
        "",
        "Structure:",
        "- 0:00-0:08 (Intro): Stripped rhythmic foundation and signature motif with gradual filter/energy opening.",
        "- 0:08-0:15 (Build): Escalating percussion tension and rising harmonic lift, ending in a crisp 1-beat pre-drop pause.",
        "- 0:15-0:32 (Drop): Full-impact rhythm section, locked sub bass, prominent lead hook with call-and-response counter-layer.",
        "- 0:32-0:45 (Variation / Outro): High-energy second pass with octave/register lift and clean bar-aligned ending.",
        "",
        f"Production & Mix: {', '.join(str(t) for t in tags)}, {dyn_note}, {width_note}, solid centered mono sub bass below 140 Hz, hardware analog saturation, crisp biting transients, no muddy reverb wash.",
    ]
    profile = taste_profile or {}
    guardrails = []
    if profile.get("preferred_tags"):
        guardrails.append("Prefer: " + ", ".join(profile["preferred_tags"]))
    if profile.get("avoid_rules"):
        guardrails.append("Avoid: " + "; ".join(rule.removeprefix("Avoid ") for rule in profile["avoid_rules"]))
    if guardrails:
        lines.append("Taste Guardrails: " + " | ".join(guardrails))
    return "\n".join(lines)


def build_lyria_request_body(
    prompt: str,
    *,
    instrumental_wav: Path | str | None = None,
    previous_interaction_id: str | None = None,
    store: bool = True,
) -> dict[str, Any]:
    """Build a valid `v1beta/interactions` request body for `lyria-4` (no unsupported fields)."""
    clean_prompt = prompt.strip()
    if not clean_prompt:
        raise ValueError("Lyria 4 requires a non-empty text prompt")

    inputs: list[dict[str, Any]] = [{"type": "text", "text": clean_prompt}]
    if instrumental_wav is not None:
        p = Path(instrumental_wav)
        if not p.is_file():
            raise FileNotFoundError(f"Instrumental reference not found: {p}")
        info = sf.info(p)
        if info.duration < MIN_REF_SEC or info.duration > MAX_REF_SEC:
            raise ValueError(
                f"Lyria 4 audio reference must be between {MIN_REF_SEC:.0f}s and {MAX_REF_SEC:.0f}s (got {info.duration:.2f}s)"
            )
        if p.suffix.lower() == ".wav":
            raw = p.read_bytes()
        else:
            from reference_dna import read_wav_stereo
            samples, rate = read_wav_stereo(p)
            buf = io.BytesIO()
            sf.write(buf, samples, rate, format="WAV", subtype="PCM_24")
            raw = buf.getvalue()
        inputs.append(
            {
                "type": "audio",
                "mime_type": "audio/wav",
                "data": base64.b64encode(raw).decode("ascii"),
            }
        )

    body: dict[str, Any] = {
        "model": "lyria-4",
        "input": inputs,
        "response_format": {"type": "audio", "mime_type": "audio/wav"},
        "store": bool(store),
    }
    if previous_interaction_id and previous_interaction_id.strip():
        body["previous_interaction_id"] = previous_interaction_id.strip()
    return body


def _extract_audio_and_plan(payload: dict[str, Any]) -> tuple[bytes, str]:
    """Extract base64 WAV audio bytes and optional song-plan text from an Interactions response."""
    audio_b64: str | None = None
    plan_parts: list[str] = []

    out_audio = payload.get("output_audio")
    if isinstance(out_audio, dict) and out_audio.get("data"):
        audio_b64 = str(out_audio["data"])

    for key in ("outputs", "steps"):
        items = payload.get(key)
        if not isinstance(items, list):
            continue
        for item in items:
            if not isinstance(item, dict):
                continue
            if item.get("type") == "audio" and item.get("data"):
                audio_b64 = str(item["data"])
            elif item.get("type") == "text" and item.get("text"):
                plan_parts.append(str(item["text"]))
            content = item.get("content")
            if isinstance(content, list):
                for part in content:
                    if not isinstance(part, dict):
                        continue
                    if part.get("type") == "audio" and part.get("data"):
                        audio_b64 = str(part["data"])
                    elif part.get("type") == "text" and part.get("text"):
                        plan_parts.append(str(part["text"]))

    if not audio_b64:
        raise RuntimeError("Lyria 4 response contained no audio payload")
    return base64.b64decode(audio_b64, validate=True), "\n".join(plan_parts).strip()


def run_lyria_4_interaction(
    out_wav: Path | str,
    body: dict[str, Any],
    *,
    api_key: str | None = None,
    timeout_secs: int = 300,
) -> dict[str, Any]:
    """Submit an explicitly approved `lyria-4` request on `v1beta/interactions` and save 48 kHz WAV."""
    _require_permission()
    for forbidden in ("system_instruction", "thinking_config", "thinking"):
        if forbidden in body:
            raise ValueError(f"Unsupported Lyria 4 field: {forbidden}")
    key = (api_key or os.getenv("GEMINI_API_KEY") or "").strip()
    if not key:
        raise ValueError("GEMINI_API_KEY is required for Lyria 4 API ($0.10/call)")
    out_path = Path(out_wav)
    if out_path.exists():
        raise FileExistsError(f"Refusing to overwrite existing audio: {out_path}")

    try:
        resp = requests.post(
            LYRIA_4_ENDPOINT,
            headers={"x-goog-api-key": key, "Content-Type": "application/json"},
            json=body,
            timeout=max(30, int(timeout_secs)),
            allow_redirects=False,
        )
    except requests.RequestException:
        raise RuntimeError("Lyria 4 API transport failed") from None

    if resp.status_code != 200:
        detail = resp.text[:300]
        if "PROHIBITED_CONTENT" in detail:
            raise RuntimeError(
                "Lyria 4 rejected the request (PROHIBITED_CONTENT): ensure reference audio is strictly instrumental and prompt has no artist names/copyrighted lyrics."
            )
        raise RuntimeError(f"Lyria 4 API HTTP {resp.status_code}: {detail}")

    data = resp.json()
    audio_bytes, song_plan = _extract_audio_and_plan(data)
    info = sf.info(io.BytesIO(audio_bytes))
    if info.format not in {"WAV", "WAVEX"} or not info.frames:
        raise ValueError("Expected nonempty WAV output from Lyria 4")

    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("xb") as f:
        f.write(audio_bytes)

    return {
        "wav_path": str(out_path),
        "interaction_id": str(data.get("id") or ""),
        "previous_interaction_id": body.get("previous_interaction_id"),
        "model": "lyria-4",
        "sample_rate": info.samplerate,
        "duration_sec": round(float(info.duration), 3),
        "song_plan": song_plan,
    }
