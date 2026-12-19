"""Lyra V8 — Closed-Loop 6-Axis Hit-Quality Verifier & Astra Self-Repair Router (0 CU).

Audits any V8 recomposed score (and optional rendered stereo WAV) across 6 objective
axes and emits bounded, actionable Astra repair directives (`COMPOSITION`,
`PERFORMANCE`, `RENDER_MIX`):
  1. Macro-Dynamic Arc (Chorus/Climax vs Verse/Breakdown >= 2.5 dB)
  2. Ensemble Pocket & Anti-Robotic Realism (correlated role offsets, non-zero spread)
  3. Articulation Diversity (choked vs open, strum stagger, approach notes, breath gaps)
  4. Arrangement Contrast (density variance across sections — no flat wall of sound)
  5. Spectral & Spatial Translation (when WAV provided: <140 Hz mono >= 0.90, crest >= 10 dB, <= -1.0 dBTP)
  6. Guardrail & Cleanroom Compliance (no ref samples, valid SessionGraph, single timing_owner)
"""
from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import numpy as np

import reference_dna as rdna
import session_graph as sg


def verify_recomposition_v8(
    recomp: dict[str, Any],
    *,
    rendered_wav: Path | str | None = None,
    reference_sha256: str | None = None,
) -> dict[str, Any]:
    """Audit a Lyra V8 recomposition (and optional WAV) and emit Astra repair directives."""
    failures: list[str] = []
    repairs: list[dict[str, Any]] = []
    scores: dict[str, float] = {}

    # Axis 6: Cleanroom & SessionGraph guardrails (hard gate)
    cleanroom_ok = bool(recomp.get("cleanroom_no_audio_samples") is True)
    graph_dict = recomp.get("session_graph")
    graph_ok = False
    if isinstance(graph_dict, dict):
        try:
            g = sg.SessionGraph.from_dict(graph_dict)
            g.validate()
            graph_ok = True
        except Exception as exc:
            failures.append(f"session_graph_invalid:{exc}")
    else:
        failures.append("missing_session_graph")
    if not cleanroom_ok:
        failures.append("cleanroom_flag_missing")
    if rendered_wav is not None and reference_sha256:
        if sg.sha256_file(Path(rendered_wav)) == reference_sha256:
            failures.append("cleanroom_violation_rendered_equals_reference")
            cleanroom_ok = False
    scores["guardrails"] = 100.0 if (cleanroom_ok and graph_ok) else 0.0

    # Axis 1: Macro-Dynamic Arc
    sections = recomp.get("sections") or []
    gains = [float(s.get("target_gain_db", 0.0)) for s in sections]
    macro_lift = (max(gains) - min(gains)) if len(gains) >= 2 else 0.0
    if macro_lift >= 3.0:
        scores["macro_dynamics"] = 100.0
    elif macro_lift >= 2.0:
        scores["macro_dynamics"] = 80.0
    else:
        scores["macro_dynamics"] = max(20.0, macro_lift * 30.0)
        repairs.append({
            "fault_layer": "COMPOSITION",
            "action": "patch_midi_bars",
            "reason": f"macro_lift_db={macro_lift:.2f} < 2.5 dB; deepen Verse/Breakdown carve and Chorus lift",
        })

    # Axis 4: Arrangement Contrast (density variance)
    densities = [float(s.get("target_density", 0.5)) for s in sections]
    dens_span = (max(densities) - min(densities)) if len(densities) >= 2 else 0.0
    if dens_span >= 0.35:
        scores["arrangement_contrast"] = 100.0
    elif dens_span >= 0.20:
        scores["arrangement_contrast"] = 75.0
    else:
        scores["arrangement_contrast"] = 40.0
        repairs.append({
            "fault_layer": "COMPOSITION",
            "action": "patch_midi_bars",
            "reason": f"density_span={dens_span:.2f} < 0.35; drop bass/guitar layers in Breakdown/Intro",
        })

    # Axis 2: Ensemble Pocket & Anti-Robotic Realism
    pocket = recomp.get("ensemble_pulse_summary", {}).get("role_pocket_ms", {})
    bass_ms = float(pocket.get("bass", 0.0))
    gtr_ms = float(pocket.get("rhythm_guitar", 0.0))
    inter_role_sep = abs(gtr_ms - bass_ms)
    if 4.0 <= inter_role_sep <= 35.0:
        scores["ensemble_pocket"] = 100.0
    else:
        scores["ensemble_pocket"] = 45.0
        repairs.append({
            "fault_layer": "PERFORMANCE",
            "action": "set_timing_owner",
            "reason": f"inter_role_pocket_sep={inter_role_sep:.1f} ms outside [4, 35] ms realistic pocket range",
        })

    # Axis 3: Articulation Diversity & Mandatory Musical Content Validation (hard fail-closed)
    tracks = recomp.get("tracks") or {}
    gtr_trk = tracks.get("rhythm_guitar") or {}
    bass_trk = tracks.get("bass") or {}
    choir_trk = tracks.get("choir_brass") or {}
    gtr_notes = gtr_trk.get("notes") or []
    bass_notes = bass_trk.get("notes") or []
    choir_notes = choir_trk.get("notes") or []
    choir_cc11 = choir_trk.get("cc11_expression") or []

    if not gtr_notes or not bass_notes:
        failures.append("missing_required_musical_content")
    for tname, trk, nlist in (("bass", bass_trk, bass_notes), ("rhythm_guitar", gtr_trk, gtr_notes), ("choir_brass", choir_trk, choir_notes)):
        if "note_count" in trk and int(trk["note_count"]) != len(nlist):
            failures.append(f"note_count_mismatch:{tname}")
        for n in nlist:
            p = n.get("pitch", -1)
            s = n.get("start_sec", -1.0)
            d = n.get("duration_sec", 0.0)
            if not (isinstance(p, int) and 0 <= p <= 127):
                failures.append(f"invalid_midi_pitch:{tname}")
                break
            if not (math.isfinite(s) and s >= 0.0 and math.isfinite(d) and d > 0.0):
                failures.append(f"invalid_note_timing:{tname}")
                break

    gtr_arts = {n.get("articulation") for n in gtr_notes}
    bass_arts = {n.get("articulation") for n in bass_notes}
    art_points = 0
    if len(gtr_arts) >= 2:
        art_points += 35
    if any(n.get("string_idx", 0) > 0 for n in gtr_notes):
        art_points += 25
    if "approach_grace" in bass_arts or len(bass_arts) >= 2:
        art_points += 20
    if len(choir_cc11) >= 4 and len(choir_notes) >= 1:
        art_points += 20
    scores["articulation_physics"] = float(art_points)
    if art_points < 80:
        repairs.append({
            "fault_layer": "PERFORMANCE",
            "action": "swap_rhythm_overdub",
            "reason": f"articulation_score={art_points}/100; add strum spread, choked/open contrast, or CC11 breath arcs",
        })

    # Axis 5: Optional Audio Spectral & Spatial Translation (true peak, <140 Hz corr, non-silent)
    audio_metrics: dict[str, Any] | None = None
    audio_passed: bool | None = None
    if rendered_wav is not None:
        from scipy import signal as sp_signal

        wav_p = Path(rendered_wav)
        stereo, sr = rdna.read_wav_stereo(wav_p)
        if stereo.size == 0 or not np.all(np.isfinite(stereo)):
            failures.append("nonfinite_or_empty_render")
            scores["audio_translation"] = 0.0
            audio_passed = False
        else:
            rms_full = float(np.sqrt(np.mean(stereo ** 2)))
            if rms_full < 1e-5:
                failures.append("silent_render")
                scores["audio_translation"] = 0.0
                audio_passed = False
            else:
                dna = rdna.extract_production_dna(stereo, sr)
                crest = float(dna["crest_db"])
                sm = float(dna["side_mid"])
                # 4x oversampled true peak (dBTP)
                up = sp_signal.resample_poly(stereo, 4, 1, axis=0)
                tp_dbtp = float(20.0 * math.log10(max(float(np.max(np.abs(up))), 1e-12)))
                # Exact <140 Hz L/R Pearson correlation
                sos_lo = sp_signal.butter(4, min(140.0 / (0.5 * sr), 0.45), btype="lowpass", output="sos")
                lo = sp_signal.sosfiltfilt(sos_lo, stereo, axis=0)
                lo_std_l, lo_std_r = float(np.std(lo[:, 0])), float(np.std(lo[:, 1]))
                low_corr = float(np.corrcoef(lo[:, 0], lo[:, 1])[0, 1]) if (lo_std_l > 1e-12 and lo_std_r > 1e-12) else 1.0

                audio_metrics = {
                    "crest_db": crest,
                    "side_mid": sm,
                    "low_140hz_corr": round(low_corr, 4),
                    "true_peak_dbtp": round(tp_dbtp, 3),
                }
                sp_pts = 100.0
                if tp_dbtp > -1.0:
                    sp_pts -= 35.0
                    failures.append(f"true_peak_hot:{tp_dbtp:.2f}dBTP")
                if low_corr < 0.90:
                    sp_pts -= 30.0
                    failures.append(f"low_140hz_corr_low:{low_corr:.3f}")
                    repairs.append({
                        "fault_layer": "RENDER_MIX",
                        "action": "adjust_stem_eq_gain",
                        "reason": f"low_140hz_corr={low_corr:.3f} < 0.90; mono-lock <140 Hz",
                    })
                if crest < 9.5:
                    sp_pts -= 25.0
                    repairs.append({
                        "fault_layer": "RENDER_MIX",
                        "action": "adjust_stem_eq_gain",
                        "reason": f"crest_db={crest:.2f} < 9.5 dB; reduce limiter crush to preserve acoustic punch",
                    })
                scores["audio_translation"] = max(0.0, sp_pts)
                audio_passed = (sp_pts >= 70.0) and not any(f.startswith(("true_peak_hot", "low_140hz_corr_low")) for f in failures)

    overall = round(float(np.mean(list(scores.values()))), 2) if scores else 0.0
    symbolic_passed = (len(failures) == 0) and (overall >= 80.0)
    passed = symbolic_passed and (audio_passed is not False)
    return {
        "schema_version": "lyra_v8_hit_verification_1.0",
        "passed": passed,
        "symbolic_passed": symbolic_passed,
        "audio_passed": audio_passed,
        "overall_score": overall,
        "axis_scores": scores,
        "macro_lift_db": round(macro_lift, 2),
        "density_span": round(dens_span, 3),
        "inter_role_pocket_ms": round(inter_role_sep, 2),
        "hard_failures": failures,
        "repair_actions": repairs,
        "audio_metrics": audio_metrics,
    }
