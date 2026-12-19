"""Stateless audio director and monotonic local revision."""
import base64
import json
import math
from pathlib import Path

from hit_critic import CircuitBreaker

MODEL = "gpt-6.3-astra"
TOKEN_CAP = 250_000
LAYERS = {
    "COMPOSITION": {"patch_midi_bars", "propose_repaint_range"},
    "PERFORMANCE": {"adjust_cover_strength", "swap_rhythm_overdub", "set_timing_owner", "adjust_choir_fusion_carve"},
    "RENDER_MIX": {"adjust_stem_eq_gain"},
}
ACTIONS = sorted(set.union(*LAYERS.values()) | {"harvest_golden_bars", "accept"})
SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "fault_layer": {"type": "string", "enum": list(LAYERS)},
        "bar_range": {"type": "array", "items": {"type": "integer"}, "minItems": 2, "maxItems": 2},
        "action": {"type": "string", "enum": ACTIONS},
        "score": {"type": "number"},
        "notes": {"type": "string"},
    },
    "required": ["fault_layer", "bar_range", "action", "score", "notes"],
}


def _text(data):
    return {"type": "input_text", "text": json.dumps(data, sort_keys=True, allow_nan=False)}


def _audio(source):
    if isinstance(source, dict) and set(source) == {"file_id"}:
        return {"type": "input_audio", "file_id": source["file_id"]}
    path = Path(source)
    if path.suffix.lower() != ".wav" or path.stat().st_size >= 37_000_000:
        raise ValueError("Use a WAV under 37 MB or an uploaded file ID")
    return {"type": "input_audio",
            "audio_url": "data:audio/wav;base64," + base64.b64encode(path.read_bytes()).decode("ascii")}


def build_cached_prefix(rules, bar_map, reference):
    anchor = _audio(reference)
    anchor["prompt_cache_breakpoint"] = {"mode": "explicit"}
    return (_text({"rules": rules, "schema": SCHEMA, "bar_map": bar_map}), anchor)


def build_listening_packet(prefix, candidate, midi_summary, alerts, song_key, performance_deltas=None):
    payload = {"midi": midi_summary, "alerts": alerts}
    if performance_deltas is not None:
        payload["performance_deltas"] = performance_deltas
    return dict(model=MODEL, reasoning={"effort": "medium"}, instructions="",
                store=False, prompt_cache_key=song_key,
                prompt_cache_options={"mode": "explicit"},
                input=[{"role": "user", "content": [*prefix, _audio(candidate),
                       _text(payload)]}],
                text={"format": {"type": "json_schema", "name": "director_action",
                                 "strict": True, "schema": SCHEMA}})


def listen(client, packet):
    # The server counts audio tokens, including uploaded file IDs.
    count = client.responses.input_tokens.count(
        model=packet["model"], input=packet["input"], instructions="")
    if not 0 < count.input_tokens < TOKEN_CAP:
        raise ValueError("Astra input must be below 250,000 tokens")
    params = dict(packet)
    cache_options = params.pop("prompt_cache_options")
    response = client.responses.create(**params, extra_body={"prompt_cache_options": cache_options})
    if response.usage.input_tokens >= TOKEN_CAP:
        raise ValueError("Astra response exceeded the input token cap")
    return parse_director_action(response.output_text)


def parse_director_action(raw_json):
    data = json.loads(raw_json)
    if not isinstance(data, dict) or set(data) != set(SCHEMA["required"]):
        raise ValueError("Invalid director fields")
    layer, action, bars, score = (data[k] for k in ("fault_layer", "action", "bar_range", "score"))
    if (not isinstance(layer, str) or not isinstance(action, str) or layer not in LAYERS
            or action not in LAYERS[layer] | {"accept", "harvest_golden_bars", "propose_repaint_range"}):
        raise ValueError("Invalid director action for fault layer")
    if (not isinstance(bars, list) or len(bars) != 2
            or any(type(n) is not int for n in bars) or not 0 <= bars[0] < bars[1]):
        raise ValueError("Expected zero-based half-open bar range")
    if type(score) not in (float, int) or not math.isfinite(score) or not 0 <= score <= 100:
        raise ValueError("Expected score in [0, 100]")
    if not isinstance(data["notes"], str):
        raise ValueError("Expected string notes")
    return data


def run_local_revision(baseline, *, prepare, verify, render, gate, direct, max_rounds=2):
    """Prepare isolated project copies. Failed copies never replace the incumbent."""
    if not 0 <= max_rounds <= 2:
        raise ValueError("Local revision supports up to two rounds")
    breaker = CircuitBreaker()
    report = gate(baseline)
    if not report["passed"]:
        raise ValueError("Baseline failed PEP")
    from colab_ace_client import remote_gpu_permission
    with remote_gpu_permission(allow_remote_gpu=False):
        best, action = baseline, direct(baseline, report)
        score = action["score"]
        return _try_local_rounds(best, action, score, breaker, prepare, verify, render, gate, direct, max_rounds)


LOCAL_ACTIONS = {
    "patch_midi_bars",
    "adjust_stem_eq_gain",
    "swap_rhythm_overdub",
    "set_timing_owner",
    "adjust_choir_fusion_carve",
}


def _try_local_rounds(best, action, score, breaker, prepare, verify, render, gate, direct, max_rounds):
    for _ in range(max_rounds):
        if action["action"] not in LOCAL_ACTIONS:
            break
        try:
            draft = prepare(best, action)
            if not verify(draft):
                raise ValueError("midi")
            candidate = render(draft)
            if Path(candidate).resolve() == Path(best).resolve():
                raise ValueError("isolated_output")
            report = gate(candidate)
            if not report["passed"]:
                raise ValueError("pep")
            reviewed = direct(candidate, report)
            if reviewed["score"] <= score:
                raise ValueError("score")
            best, action, score = candidate, reviewed, reviewed["score"]
        except PermissionError:
            raise
        except (ValueError, RuntimeError, OSError) as exc:
            breaker.strike(type(exc).__name__, str(exc))
    return best, action
