"""Native listening only. Invoke remote backends only with explicit listening approval."""
from __future__ import annotations

import base64
import json
import math
import os
from pathlib import Path
from typing import Any

import requests

from soul_composer_v8 import (
    AUDIO_NATIVE_MODEL_ALLOWLIST, AudioTokensRequiredError, require_audio_native_backend,
)

MIN_PASS_SCORE = 7.0
CRITIC_AXES = ("hook_catchiness", "human_pocket", "timbral_realism")


def _score(value, name):
    if type(value) not in (float, int) or not 1 <= value <= 10 or not math.isfinite(value):
        raise ValueError(f"{name} must be a finite number from 1 to 10")
    return float(value)


def parse_critic_verdict(raw_json_or_dict, *, min_pass_score: float = MIN_PASS_SCORE) -> dict:
    raw = json.loads(raw_json_or_dict) if isinstance(raw_json_or_dict, str) else raw_json_or_dict
    axes = raw.get("scores", raw) if isinstance(raw, dict) else None
    if not isinstance(axes, dict):
        raise ValueError("Expected a JSON object with critic scores")
    threshold = _score(min_pass_score, "min_pass_score")
    scores = {axis: _score(axes.get(axis), axis) for axis in CRITIC_AXES}
    weakest = min(scores, key=scores.get)
    passed = all(score >= threshold for score in scores.values())
    return {
        "schema_version": "lyra_v9_audio_critic_1.0",
        "passed": passed,
        "verdict": "producer_approved" if passed else "slop_rejected",
        "min_pass_score": threshold,
        "overall_score": round(sum(scores.values()) / 3.0, 2),
        "min_axis_score": scores[weakest],
        "scores": scores,
        "weakest_axis": weakest,
        "edit_instruction": str(raw.get("edit_instruction", "")),
    }


def _check_clips(backend, rendered_wav, reference_wav):
    clips = [Path(rendered_wav)]
    if reference_wav is not None:
        clips.append(Path(reference_wav))
    require_audio_native_backend(backend, clips)
    # The composer allows an offline fixture. A critic must always listen.
    if getattr(backend, "model_id", None) not in AUDIO_NATIVE_MODEL_ALLOWLIST:
        raise AudioTokensRequiredError("Native listening is required")
    return clips


def _inputs(backend, rendered_wav, reference_wav, reference_dna):
    clips = _check_clips(backend, rendered_wav, reference_wav)
    prompt = (
        "Listen to the first WAV as producer. The optional second WAV is a reference only. "
        "Return only JSON with numeric scores from 1 to 10 for " + ", ".join(CRITIC_AXES)
        + " and one actionable edit_instruction for the weakest axis. Reference data: "
        + json.dumps(reference_dna, allow_nan=False)
    )
    return prompt, [base64.b64encode(p.read_bytes()).decode("ascii") for p in clips]


class GeminiAudioCriticBackend:
    is_ai_model = supports_native_audio_tokens = True
    model_id = "gemini-4-hydrogen"

    def critique(self, *, rendered_wav, reference_wav=None, reference_dna=None):
        prompt, audio = _inputs(self, rendered_wav, reference_wav, reference_dna)
        parts = [{"text": prompt}]
        parts.extend({"inlineData": {"mimeType": "audio/wav", "data": data}} for data in audio)
        response = requests.post(
            f"https://generativelanguage.googleapis.com/v1beta/models/{self.model_id}:generateContent",
            headers={"x-goog-api-key": os.environ["GEMINI_API_KEY"]},
            json={"contents": [{"parts": parts}], "generationConfig": {"responseMimeType": "application/json"}},
            allow_redirects=False, timeout=90,
        )
        response.raise_for_status()
        return response.json()["candidates"][0]["content"]["parts"][0]["text"]


class AstraAudioCriticBackend:
    is_ai_model = supports_native_audio_tokens = True
    model_id = "gpt-6.3-astra"

    def critique(self, *, rendered_wav, reference_wav=None, reference_dna=None):
        prompt, audio = _inputs(self, rendered_wav, reference_wav, reference_dna)
        content = [{"type": "text", "text": prompt}]
        content.extend({"type": "input_audio", "input_audio": {"data": data, "format": "wav"}}
                       for data in audio)
        response = requests.post(
            "https://api.openai.com/v1/chat/completions",
            headers={"Authorization": "Bearer " + os.environ["OPENAI_API_KEY"]},
            json={"model": self.model_id, "store": False, "messages": [{"role": "user", "content": content}],
                  "response_format": {"type": "json_object"}},
            allow_redirects=False, timeout=90,
        )
        response.raise_for_status()
        return response.json()["choices"][0]["message"]["content"]


def critique_audio_render(rendered_wav: Path | str, *, backend: Any,
                          reference_wav: Path | str | None = None, reference_dna: dict | None = None,
                          min_pass_score: float = MIN_PASS_SCORE) -> dict:
    clips = _check_clips(backend, rendered_wav, reference_wav)
    _score(min_pass_score, "min_pass_score")
    raw = backend.critique(rendered_wav=clips[0], reference_wav=clips[1] if len(clips) > 1 else None,
                           reference_dna=reference_dna)
    return parse_critic_verdict(raw, min_pass_score=min_pass_score)
