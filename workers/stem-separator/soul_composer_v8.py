"""Lyra Soul composition boundary. Soul uses 16 steps per bar, V8 uses seconds."""
import base64
import copy
import json
import math
import os
import sys
from pathlib import Path

import requests

import astra_director
import astra_recomposer_v8
import hit_verifier_v8
import lyras_soul
import session_graph as sg

AUDIO_NATIVE_MODEL_ALLOWLIST = frozenset({
    "gpt-6.3-astra", "gpt-audio", "gpt-4o-audio-preview",
    "gemini-4-hydrogen", "gemini-4-neon", "gemini-4-carbon",
})
PRESETS = {"bass": "sfz_contrabass", "rhythm_guitar": "sfz_acoustic_guitar",
           "choir_brass": "sfz_choir", "drums": "sfz_drums", "piano": "sfz_piano"}
RANGES = {"sfz_contrabass": (28, 60), "sfz_acoustic_guitar": (40, 88),
          "sfz_choir": (36, 84), "sfz_piano": (21, 108)}


class AudioTokensRequiredError(ValueError):
    pass


def require_audio_native_backend(backend, audio_clips):
    if type(backend) is OfflineV8Backend and backend.is_ai_model is False:
        return
    if (getattr(backend, "is_ai_model", None) is not True
            or getattr(backend, "supports_native_audio_tokens", False) is not True
            or getattr(backend, "model_id", None) not in AUDIO_NATIVE_MODEL_ALLOWLIST):
        raise AudioTokensRequiredError("An allowlisted native audio model is required")
    if not audio_clips or not all(isinstance(p, (str, os.PathLike)) and Path(p).is_file()
                                  and Path(p).stat().st_size for p in audio_clips):
        raise AudioTokensRequiredError("Existing nonempty audio clips are required")


def _step_sec(graph):
    num, den = sg.parse_timesignature(graph.get("timesignature", "4/4"))
    return 60 * num / (4 * den * graph.get("nominal_bpm", 120))


def recomposition_to_soul_mix_plan(recomp, stem_wavs=None) -> dict:
    meta = copy.deepcopy(recomp)
    tracks = meta.pop("tracks")
    graph = meta.get("session_graph", {})
    owner = graph.get("timing_owner", meta.get("timing_owner", "performance_transfer"))
    if owner not in sg.VALID_TIMING_OWNERS or meta.get("timing_owner", owner) != owner:
        raise ValueError("Invalid or conflicting timing_owner")
    unit = _step_sec(graph)
    midi = []
    for name, track in tracks.items():
        track.update(name=name, preset=PRESETS.get(name, track.get("preset", name)))
        for note in track["notes"]:
            note["step"] = note.pop("start_sec") / unit
            note["duration_steps"] = note.pop("duration_sec") / unit
        midi.append(track)
    return dict(midi_tracks=midi, tracks={k: {"gain_db": 0.} for k in stem_wavs or {}},
                timing_owner=owner, v8=meta)


def soul_mix_plan_to_recomposition(mix_plan, blueprint) -> dict:
    result = copy.deepcopy(mix_plan.get("v8") or astra_recomposer_v8.recompose_from_blueprint(blueprint))
    graph = result.setdefault("session_graph", {"timing_owner": "performance_transfer"})
    owner = graph["timing_owner"]
    unit = _step_sec(graph)
    tracks = {}
    for item in [mix_plan, result, *mix_plan["midi_tracks"], *mix_plan.get("tracks", {}).values()]:
        if isinstance(item, dict) and item.get("timing_owner", owner) != owner:
            raise ValueError("Conflicting timing_owner")
    if owner not in sg.VALID_TIMING_OWNERS:
        raise ValueError("Invalid timing_owner")
    for tr in copy.deepcopy(mix_plan["midi_tracks"]):
        name = tr.pop("name")
        if not name or name in tracks:
            raise ValueError("Missing or duplicate track name")
        for n in tr["notes"]:
            if n.get("timing_owner", owner) != owner:
                raise ValueError("Conflicting timing_owner")
            if type(n["pitch"]) is not int or not 0 <= n["pitch"] <= 127:
                raise ValueError("Invalid MIDI pitch")
            for key, dest in [("step", "start_sec"), ("duration_steps", "duration_sec")]:
                value = float(n.pop(key))*unit
                if not math.isfinite(value) or value < 0:
                    raise ValueError("Invalid note timing")
                n[dest] = value
            if type(n.setdefault("velocity", 80)) is not int or not 1 <= n["velocity"] <= 127:
                raise ValueError("Invalid velocity")
        tr["note_count"] = len(tr["notes"])
        tracks[name] = tr
    result["tracks"] = tracks
    return result


class OfflineV8Backend:
    is_ai_model = False
    name = "offline_v8"

    def __init__(self, **options):
        self.options = options

    def compose(self, *, blueprint, dossier, previous, repair_prompt, **kwargs):
        if previous is None:
            return astra_recomposer_v8.recompose_from_blueprint(blueprint, **self.options)
        if "macro_lift_db=" in repair_prompt or "density_span=" in repair_prompt or "inter_role_pocket_sep=" in repair_prompt:
            scripts = str(Path(__file__).resolve().parents[2]/"scripts")
            if scripts not in sys.path:
                sys.path.insert(0, scripts)
            from lyra_v8_studio import run_closed_loop_repair
            previous, _, _ = run_closed_loop_repair(previous, max_rounds=1)
        plan = recomposition_to_soul_mix_plan(previous)
        maps = dossier["stem_harmonic_maps"]
        by_bar = {}
        for role, sheet in maps.items():
            if "drum" in role.lower():
                continue
            for bar in sheet["bars"]:
                if bar["active"]:
                    by_bar.setdefault(bar["bar"], []).append(set(bar["pcs"] or bar.get("strong_pcs", [])))
        bass = {round(n["step"]/4): n["pitch"] for t in plan["midi_tracks"] if t["name"] == "bass"
                for n in t["notes"]}
        last_pair = None
        for track in plan["midi_tracks"]:
            lo, hi = RANGES.get(track["preset"], (0, 127))
            for idx, note in enumerate(track["notes"]):
                a, b = note["step"], note["step"] + note["duration_steps"]
                chords = [pcs for bar in range(int(a//16), int(b//16)+1) for pcs in by_bar.get(bar, [])]
                def cost(p):
                    conflicts = sum(p%12 not in pcs and any((p+d)%12 in pcs for d in (-1, 1))
                                    for pcs in chords)
                    return conflicts, abs(p-note["pitch"])
                note["pitch"] = min(range(lo, hi+1), key=cost)
                if "humanized_acoustic_dynamics" in repair_prompt:
                    note["velocity"] = max(1, min(127, note["velocity"] + (6 if idx%2 else -6)))
                lower = bass.get(round(a/4))
                if track["name"] == "choir_brass" and lower is not None:
                    # Choose the nearest octave inversion that avoids parallel motion.
                    if last_pair and "bach_mozart_contrary_motion" in repair_prompt:
                        upper, old_bass = last_pair
                        choices = [p for p in range(48, hi+1) if (p-note["pitch"])%12 == 0
                                   and (p-upper)*(lower-old_bass) <= 0]
                        if choices:
                            note["pitch"] = min(choices, key=lambda p: abs(p-upper))
                    last_pair = note["pitch"], lower
        return soul_mix_plan_to_recomposition(plan, blueprint)


def _prompt(dossier, user_prompt, previous, repair_prompt):
    public = {**dossier, "local_treatise_excerpts": {}}
    return "\n".join([lyras_soul.format_call1_soul_prompt(public),
                      lyras_soul.format_call2_soul_prompt(public), json.dumps(dossier["song_grid"]),
                      user_prompt, repair_prompt,
                      "Return JSON only: midi_tracks list, names bass, rhythm_guitar, choir_brass. "
                      "Use original notes with pitch, velocity, step and duration_steps (16 steps/bar). "
                      "Include strum string_idx, articulation, choir cc11_expression and preserve timing.",
                      json.dumps(recomposition_to_soul_mix_plan(previous)["midi_tracks"] if previous else [])])


class AstraAudioBackend:
    name = "astra"
    is_ai_model = supports_native_audio_tokens = True
    model_id = "gpt-6.3-astra"

    def compose(self, *, blueprint, dossier, audio_clips, user_prompt, previous, repair_prompt):
        require_audio_native_backend(self, audio_clips)
        from openai import OpenAI
        prompt = _prompt(dossier, user_prompt, previous, repair_prompt)
        packet = astra_director.build_listening_packet(
            [astra_director._audio(p) for p in audio_clips[:-1]], audio_clips[-1],
            blueprint, [], blueprint["source_sha256"])
        response = OpenAI(max_retries=0).responses.create(
            model=self.model_id, input=packet["input"], instructions=prompt, store=False,
            text={"format": {"type": "json_object"}})
        return json.loads(response.output_text)


class GeminiAudioBackend:
    name = "gemini"
    is_ai_model = supports_native_audio_tokens = True
    model_id = "gemini-4-hydrogen"

    def compose(self, *, blueprint, dossier, audio_clips, user_prompt, previous, repair_prompt):
        require_audio_native_backend(self, audio_clips)
        prompt = _prompt(dossier, user_prompt, previous, repair_prompt)
        parts = [{"text": prompt + "\n" + json.dumps(blueprint)}]
        for path in audio_clips:
            parts.append({"inlineData": {"mimeType": "audio/wav",
                          "data": base64.b64encode(Path(path).read_bytes()).decode()}})
        response = requests.post(
            f"https://generativelanguage.googleapis.com/v1beta/models/{self.model_id}:generateContent",
            headers={"x-goog-api-key": os.environ["GEMINI_API_KEY"]},
            json={"contents": [{"parts": parts}], "generationConfig": {"responseMimeType": "application/json"}},
            timeout=180, allow_redirects=False)
        response.raise_for_status()
        return json.loads(response.json()["candidates"][0]["content"]["parts"][0]["text"])


def compose_with_lyra_soul(repo_root, blueprint, *, backend=None, stem_wavs=None, audio_clips=None,
                           user_prompt="", max_repair_rounds=2, transfer_groove=False) -> dict:
    backend = OfflineV8Backend() if backend is None else backend
    clips = list(audio_clips or [])
    require_audio_native_backend(backend, clips)
    if not stem_wavs and clips:
        stem_wavs = {f"Reference_{i}": Path(p) for i, p in enumerate(clips)}
    options = getattr(backend, "options", {})
    base = astra_recomposer_v8.recompose_from_blueprint(blueprint, **options)
    graph = base["session_graph"]
    theory = dict(key=graph["keyscale"], bars=base["ensemble_pulse_summary"]["total_bars"])
    # Soul v3 assumes four beats per bar. Match its analysis windows to V8's actual meter.
    dossier = lyras_soul.build_soul_dossier(Path(repo_root), theory, stem_wavs or {}, 15/_step_sec(graph))
    dossier["song_grid"].update(bpm=graph["nominal_bpm"], meter=graph["timesignature"])
    dossier.setdefault("verifier_thresholds", {}).update(max_strong_beat_clash_ratio=0.,
                                                        require_harmonic_coverage=True)
    previous, repair_prompt, history = None, "", []
    for round_no in range(max(0, max_repair_rounds)+1):
        require_audio_native_backend(backend, clips)
        if type(backend) is OfflineV8Backend and round_no == 0:
            candidate = base
        else:
            candidate = backend.compose(blueprint=blueprint, dossier=dossier, audio_clips=clips,
                                        user_prompt=user_prompt, previous=previous, repair_prompt=repair_prompt)
        try:
            if "midi_tracks" in candidate:
                plan = recomposition_to_soul_mix_plan(base, stem_wavs)
                plan.update({k: candidate[k] for k in ("midi_tracks", "timing_owner") if k in candidate})
            else:
                plan = recomposition_to_soul_mix_plan(candidate, stem_wavs)
            recomp = soul_mix_plan_to_recomposition(plan, blueprint)
            if recomp["session_graph"]["timing_owner"] != graph["timing_owner"]:
                raise ValueError("Changed timing_owner")
        except (KeyError, TypeError, ValueError) as exc:
            if round_no >= max_repair_rounds:
                raise
            repair_prompt = lyras_soul.build_soul_repair_prompt(
                {"violations": [{"law": "invalid_score", "detail": str(exc)}]}, dossier)
            continue
        if transfer_groove:
            from articulation_physics_v8 import transfer_decoded_groove
            transfer_decoded_groove(recomp, blueprint["micro_groove"])
        plan = recomposition_to_soul_mix_plan(recomp, stem_wavs)
        soul = lyras_soul.verify_soul_composition(plan, dossier, instrument_ranges=RANGES)
        # Soul v3 only thresholds clash ratios at >=4 checks. A single clash still fails here.
        if soul.get("metrics", {}).get("strong_beat_clashes") and not any(
                v["law"] == "stem_harmonic_lock" for v in soul["violations"]):
            soul["violations"].append({"law": "stem_harmonic_lock", "detail": "Strong-beat clash"})
        for role in stem_wavs or {}:
            if not dossier["stem_harmonic_maps"].get(role, {}).get("bars"):
                soul["violations"].append({"law": "missing_map", "detail": f"No lead sheet for {role}"})
        if soul.get("violations"):
            soul.update(passed=False, violation_count=len(soul["violations"]))
        v8 = hit_verifier_v8.verify_recomposition_v8(recomp)
        history.append(dict(round=round_no, score=v8["overall_score"], passed=soul["passed"] and v8["passed"]))
        if history[-1]["passed"] or round_no >= max_repair_rounds:
            break
        previous = recomp
        repair_prompt = lyras_soul.build_soul_repair_prompt(soul, dossier) + json.dumps(
            [v8["hard_failures"], v8["repair_actions"]])
    return dict(recomposition=recomp, soul_verification=soul, v8_verification=v8,
                repair_rounds=round_no, repair_history=history, backend_name=getattr(backend, "name", type(backend).__name__))
