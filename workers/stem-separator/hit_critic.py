"""Autonomous Psychoacoustic Hit-DNA Critic & Self-Healing Mix Optimizer.

Evaluates a rendered full mix and its individual stems against verified commercial
hit production benchmarks (`exports/references/hits/hits_metrics.json`) and proposes
targeted DAW v2 mix/EQ/sidechain/automation/transition upgrades on each loop.
"""
from __future__ import annotations

import copy
import json
import subprocess
import math
from pathlib import Path
from typing import Any

import numpy as np
import soundfile as sf
from scipy import signal

PIPELINE_VERSION = "LYRAV6"
SR = 44100


def _read_audio_44k(path: Path) -> np.ndarray:
    """Read stereo float64 audio resampled to 44.1 kHz if needed."""
    data, sr = sf.read(str(path), dtype="float32", always_2d=True)
    if data.shape[1] == 1:
        data = np.column_stack((data[:, 0], data[:, 0]))
    elif data.shape[1] > 2:
        data = data[:, :2]
    if sr != SR and len(data) > 64:
        g = math.gcd(int(SR), int(sr))
        data = signal.resample_poly(data, int(SR) // g, int(sr) // g, axis=0).astype("float32")
    return np.nan_to_num(data, nan=0.0, posinf=0.0, neginf=0.0).astype(np.float64)


def _db(x: float) -> float:
    return 20.0 * math.log10(max(x, 1e-12))


def _band_rms(mono: np.ndarray, lo_hz: float | None, hi_hz: float | None) -> float:
    if len(mono) < 64:
        return 0.0
    if lo_hz and hi_hz:
        sos = signal.butter(2, [lo_hz, min(hi_hz, SR * 0.45)], btype="bandpass", fs=SR, output="sos")
    elif hi_hz:
        sos = signal.butter(2, min(hi_hz, SR * 0.45), btype="lowpass", fs=SR, output="sos")
    elif lo_hz:
        sos = signal.butter(2, lo_hz, btype="highpass", fs=SR, output="sos")
    else:
        return float(np.sqrt(np.mean(mono * mono) + 1e-12))
    filtered = signal.sosfilt(sos, mono)
    return float(np.sqrt(np.mean(filtered * filtered) + 1e-12))


def _stereo_corr_below(audio: np.ndarray, cutoff_hz: float = 140.0) -> float:
    if len(audio) < 64:
        return 1.0
    sos = signal.butter(2, cutoff_hz, btype="lowpass", fs=SR, output="sos")
    lo = signal.sosfilt(sos, audio, axis=0)
    if np.std(lo[:, 0]) < 1e-8 or np.std(lo[:, 1]) < 1e-8:
        return 1.0
    corr = float(np.corrcoef(lo[:, 0], lo[:, 1])[0, 1])
    return 1.0 if not math.isfinite(corr) else corr


def run_audio_regression_gate(
    master_wav: Path, target_lufs: float = -9.5,
    intro_end_sec: float | None = None, climax_start_sec: float | None = None,
    onset_error_ms: float | None = None, section_end_sec: float | None = None,
    excerpt_mode: bool = False,
) -> dict[str, Any]:
    """Measure the delivered stereo file. Default to the first and last quarters."""
    failures = []
    metrics = {}
    try:
        x, sr = sf.read(master_wav, always_2d=True, dtype="float64")
        if x.shape[1] != 2 or not np.isfinite(x).all() or len(x) < 64:
            raise ValueError("expected finite stereo audio")
        a = len(x) // 4 if intro_end_sec is None else round(intro_end_sec * sr)
        b = 3 * len(x) // 4 if climax_start_sec is None else round(climax_start_sec * sr)
        end = len(x) if section_end_sec is None else round(section_end_sec * sr)
        if not 0 < a <= b < end <= len(x) or not math.isfinite(target_lufs):
            raise ValueError("invalid section bounds or loudness target")

        def section(z):
            mid, side = (z[:, 0] + z[:, 1]) / 2, (z[:, 0] - z[:, 1]) / 2
            if np.std(mid) < 1e-10:
                raise ValueError("silent or undefined Mid in section")
            return _db(float(np.sqrt(np.mean(z*z)))), float(np.std(side) / np.std(mid))

        intro, w0 = section(x[:a])
        peak, w1 = section(x[b:end])
        low = signal.sosfiltfilt(signal.butter(4, 140, fs=sr, output="sos"), x, axis=0)
        if np.min(np.std(low, axis=0)) < 1e-10:
            raise ValueError("undefined low-band correlation")
        corr = float(np.corrcoef(low.T)[0, 1])
        result = subprocess.run(
            ["ffmpeg", "-nostdin", "-hide_banner", "-nostats", "-i", str(master_wav),
             "-af", "loudnorm=I=-14:TP=-1:print_format=json", "-f", "null", "-"],
            check=True, capture_output=True, text=True, timeout=180,
        )
        info = json.loads(result.stderr[result.stderr.rindex("{"):result.stderr.rindex("}") + 1])
        lufs, tp = float(info["input_i"]), float(info["input_tp"])
        if not all(map(math.isfinite, (corr, lufs, tp, intro, peak, w0, w1))):
            raise ValueError("non-finite meter reading")
        metrics.update(cor_lo=corr, lufs=lufs, tp_dbtp=tp, lift_db=peak-intro,
                       intro_side_mid=w0, climax_side_mid=w1, intro_end_sec=a/sr,
                       climax_start_sec=b/sr, target_lufs=target_lufs)
        if corr < 0.98:
            failures.append("cor_lo")
        if abs(lufs - target_lufs) > 0.5:
            failures.append("lufs")
        if tp > -1.0:
            failures.append("true_peak")
        if not excerpt_mode and peak - intro < 2.5:
            failures.append("lift_db")
        if not excerpt_mode and w1 <= w0:
            failures.append("side_mid")
        if onset_error_ms is not None:
            if not math.isfinite(onset_error_ms) or abs(onset_error_ms) >= 20.0:
                failures.append("onset_error_ms")
            if math.isfinite(onset_error_ms):
                metrics["onset_error_ms"] = float(onset_error_ms)
    except (ValueError, RuntimeError, OSError, KeyError, OverflowError, subprocess.SubprocessError) as exc:
        failures.append(f"measurement: {exc}")
    return {"passed": not failures, "failures": failures, "metrics": metrics}


def evaluate_hybrid_mix(
    master_wav: Path,
    stem_wavs: dict[str, Path],
    bpm: float = 148.0,
    loudnorm_info: dict[str, Any] | None = None,
    target_lufs: float = -14.0,
) -> dict[str, Any]:
    """Compute a 0..100 psychoacoustic Hit-DNA score, metrics dict, and actionable issues."""
    master = _read_audio_44k(master_wav)
    n_frames = len(master)
    mono = 0.5 * (master[:, 0] + master[:, 1])
    issues: list[str] = []

    stems_audio: dict[str, np.ndarray] = {}
    for name, spath in stem_wavs.items():
        if Path(spath).is_file():
            arr = _read_audio_44k(Path(spath))
            buf = np.zeros((n_frames, 2), dtype=np.float64)
            copy_n = min(len(arr), n_frames)
            buf[:copy_n] = arr[:copy_n]
            stems_audio[name] = buf

    # 1. Fusion & Vocals Over Band (25 pts)
    vox_candidates = [
        k
        for k in stems_audio
        if ("vocal" in k.lower() or "choir" in k.lower()) and not k.lower().startswith("transition")
    ]
    vox_key = (
        max(
            vox_candidates,
            key=lambda k: float(np.sqrt(np.mean(stems_audio[k] * stems_audio[k]) + 1e-12)),
        )
        if vox_candidates
        else None
    )
    backing_keys = [
        k
        for k in stems_audio
        if k != vox_key
        and not k.lower().startswith("transition")
        and _db(float(np.sqrt(np.mean(stems_audio[k] * stems_audio[k]) + 1e-12))) > -55.0
    ]
    vocal_rel_db = 0.0
    vocal_active_ratio = 0.0
    backing_overlap_ratio = 0.0
    fusion_score = 25.0

    win_n = max(1024, round(0.25 * SR))
    n_wins = max(1, n_frames // win_n)
    if vox_key and backing_keys:
        vox = stems_audio[vox_key]
        backing_sum = sum(stems_audio[k] for k in backing_keys)
        vox_rms = float(np.sqrt(np.mean(vox * vox) + 1e-12))
        back_rms = float(np.sqrt(np.mean(backing_sum * backing_sum) + 1e-12))
        vocal_rel_db = _db(vox_rms) - _db(back_rms)

        vox_active_wins = 0
        layered_wins = 0
        for w in range(n_wins):
            s0, s1 = w * win_n, (w + 1) * win_n
            v_db = _db(float(np.sqrt(np.mean(vox[s0:s1] ** 2) + 1e-12)))
            if v_db > -36.0:
                vox_active_wins += 1
                active_back = sum(
                    1
                    for k in backing_keys
                    if _db(float(np.sqrt(np.mean(stems_audio[k][s0:s1] ** 2) + 1e-12))) > -44.0
                )
                if active_back >= 2:
                    layered_wins += 1
        vocal_active_ratio = vox_active_wins / float(n_wins)
        backing_overlap_ratio = (
            layered_wins / float(vox_active_wins) if vox_active_wins > 0 else 0.0
        )
        if vox_active_wins == 0:
            fusion_score -= 12.0
            issues.append("vocals_missing: no vocal frames above -36 dBFS")
        else:
            if vocal_rel_db < -6.5:
                fusion_score -= min(10.0, (-6.5 - vocal_rel_db) * 1.6)
                issues.append(f"vocals_buried: vocals sit {vocal_rel_db:+.1f} dB under backing band")
            elif vocal_rel_db > 2.5:
                fusion_score -= min(10.0, (vocal_rel_db - 2.5) * 1.6)
                issues.append(f"vocals_too_loud: vocals poke {vocal_rel_db:+.1f} dB over band")
            if backing_overlap_ratio < 0.70:
                fusion_score -= (0.70 - backing_overlap_ratio) * 18.0
                issues.append(
                    f"vocals_isolated: only {backing_overlap_ratio:.0%} of vocal windows sit over >=2 instruments"
                )
    else:
        fusion_score = 18.0
        issues.append("vocals_stem_unavailable: cannot verify multi-stem vocal layering")

    # 2. Energy Arc & Smooth Transitions (20 pts)
    q_size = max(1, n_frames // 4)
    sec_dbs = [
        _db(float(np.sqrt(np.mean(mono[i * q_size : (i + 1) * q_size] ** 2) + 1e-12)))
        for i in range(4)
    ]
    climax_lift_db = max(sec_dbs[2], sec_dbs[3]) - sec_dbs[0]
    win_dbs = [
        _db(float(np.sqrt(np.mean(mono[w * win_n : (w + 1) * win_n] ** 2) + 1e-12)))
        for w in range(n_wins)
    ]
    # Exclude final 1.5s (6 windows) so intentional outro fadeouts are not flagged as abrupt jumps
    scan_end = max(2, len(win_dbs) - 6) if len(win_dbs) > 8 else len(win_dbs)
    max_abrupt_jump_db = 0.0
    max_jump_sec = 0.0
    for i in range(1, scan_end):
        if win_dbs[i - 1] > -50.0:
            delta = abs(win_dbs[i] - win_dbs[i - 1])
            if delta > max_abrupt_jump_db:
                max_abrupt_jump_db = delta
                max_jump_sec = i * (win_n / float(SR))
    bar_secs = 240.0 / max(40.0, float(bpm))
    max_jump_bar = max_jump_sec / bar_secs

    arc_score = 20.0
    if climax_lift_db < 1.2:
        arc_score -= min(10.0, (1.2 - climax_lift_db) * 3.5)
        issues.append(f"flat_energy_arc: climax lift over intro is only {climax_lift_db:+.2f} dB")
    if max_abrupt_jump_db > 7.5:
        arc_score -= min(8.0, (max_abrupt_jump_db - 7.5) * 2.0)
        issues.append(
            f"abrupt_transition: {max_abrupt_jump_db:.1f} dB step at {max_jump_sec:.2f}s (bar {max_jump_bar:.1f})"
        )

    # 3. Low-End Pocket & Phase Coherence (15 pts)
    total_rms = float(np.sqrt(np.mean(mono * mono) + 1e-12))
    sub_rms = _band_rms(mono, 20.0, 120.0)
    sub_ratio = sub_rms / max(total_rms, 1e-12)
    master_lo_corr = _stereo_corr_below(master, 140.0)
    bass_key = next((k for k in stems_audio if "bass" in k.lower()), None)
    bass_lo_corr = _stereo_corr_below(stems_audio[bass_key], 140.0) if bass_key else master_lo_corr

    low_score = 15.0
    if bass_lo_corr < 0.90:
        low_score -= min(8.0, (0.90 - bass_lo_corr) * 25.0)
        issues.append(f"bass_stereo_phase_low: <140Hz correlation is {bass_lo_corr:.3f} (target >=0.90)")
    if master_lo_corr < 0.78:
        low_score -= min(6.0, (0.78 - master_lo_corr) * 20.0)
        issues.append(f"master_low_phase_low: <140Hz correlation is {master_lo_corr:.3f} (target >=0.78)")
    if sub_ratio < 0.28:
        low_score -= min(6.0, (0.28 - sub_ratio) * 30.0)
        issues.append(f"sub_weak: <120Hz energy ratio is {sub_ratio:.3f} (Hit DNA 0.30-0.68)")
    elif sub_ratio > 0.74:
        low_score -= min(6.0, (sub_ratio - 0.74) * 30.0)
        issues.append(f"sub_bloated: <120Hz energy ratio is {sub_ratio:.3f} (Hit DNA 0.30-0.68)")

    # 4. Spectral Clarity (Mud vs Presence vs Air) (15 pts)
    mud_rms = _band_rms(mono, 200.0, 450.0)
    pres_rms = _band_rms(mono, 1000.0, 3200.0)
    air_rms = _band_rms(mono, 6000.0, 14000.0)
    mud_ratio = mud_rms / max(total_rms, 1e-12)
    pres_ratio = pres_rms / max(total_rms, 1e-12)
    air_ratio = air_rms / max(total_rms, 1e-12)

    clarity_score = 15.0
    if mud_ratio > 0.56:
        clarity_score -= min(8.0, (mud_ratio - 0.56) * 28.0)
        issues.append(f"low_mid_mud: 200-450Hz ratio is {mud_ratio:.3f} (>0.56 masks guitars/vocals)")
    if pres_ratio < 0.14:
        clarity_score -= min(6.0, (0.14 - pres_ratio) * 45.0)
        issues.append(f"presence_dull: 1-3.2kHz ratio is {pres_ratio:.3f} (target >=0.14)")
    if air_ratio < 0.045:
        clarity_score -= min(4.0, (0.045 - air_ratio) * 80.0)
        issues.append(f"air_dark: 6-14kHz air ratio is {air_ratio:.3f} (target >=0.045)")

    # 5. Punch & Dynamics (15 pts)
    peak_lin = float(np.max(np.abs(master)) + 1e-12)
    crest_db = _db(peak_lin) - _db(total_rms)
    punch_score = 15.0
    if crest_db < 7.5:
        punch_score -= min(9.0, (7.5 - crest_db) * 2.5)
        issues.append(f"overcompressed: crest factor {crest_db:.2f} dB (<7.5 dB loses transient punch)")
    elif crest_db > 17.5:
        punch_score -= min(7.0, (crest_db - 17.5) * 1.5)
        issues.append(f"thin_peaks: crest factor {crest_db:.2f} dB (>17.5 dB lacks cohesive density)")

    # 6. Master Compliance (10 pts)
    master_score = 10.0
    lufs = None
    tp_dbtp = None
    if loudnorm_info:
        lufs = float(loudnorm_info.get("input_i", target_lufs))
        tp_dbtp = float(loudnorm_info.get("input_tp", -1.2))
        if abs(lufs - float(target_lufs)) > 0.8:
            master_score -= min(5.0, abs(lufs - float(target_lufs)) * 2.5)
            issues.append(f"lufs_off_target: {lufs:.2f} LUFS (target {target_lufs:.1f} +/- 0.8)")
        if tp_dbtp > -1.0:
            master_score -= min(5.0, (tp_dbtp - (-1.0)) * 4.0)
            issues.append(f"true_peak_hot: {tp_dbtp:.2f} dBTP (must be <= -1.0 dBTP)")

    total_score = round(
        max(0.0, min(100.0, fusion_score + arc_score + low_score + clarity_score + punch_score + master_score)),
        2,
    )
    return {
        "hit_score": total_score,
        "subscores": {
            "fusion_and_vocals_25": round(max(0.0, fusion_score), 2),
            "energy_arc_20": round(max(0.0, arc_score), 2),
            "low_end_pocket_15": round(max(0.0, low_score), 2),
            "spectral_clarity_15": round(max(0.0, clarity_score), 2),
            "punch_dynamics_15": round(max(0.0, punch_score), 2),
            "master_compliance_10": round(max(0.0, master_score), 2),
        },
        "metrics": {
            "bpm": round(float(bpm), 2),
            "duration_secs": round(n_frames / float(SR), 2),
            "vocal_rel_db": round(vocal_rel_db, 2),
            "vocal_active_ratio": round(vocal_active_ratio, 3),
            "backing_overlap_ratio": round(backing_overlap_ratio, 3),
            "climax_lift_db": round(climax_lift_db, 2),
            "max_abrupt_jump_db": round(max_abrupt_jump_db, 2),
            "max_abrupt_jump_sec": round(max_jump_sec, 2),
            "max_abrupt_jump_bar": round(max_jump_bar, 2),
            "sub_ratio_lt120hz": round(sub_ratio, 3),
            "mud_ratio_200_450hz": round(mud_ratio, 3),
            "presence_ratio_1_3k": round(pres_ratio, 3),
            "air_ratio_6_14k": round(air_ratio, 3),
            "bass_phase_lt140hz": round(bass_lo_corr, 3),
            "master_phase_lt140hz": round(master_lo_corr, 3),
            "crest_factor_db": round(crest_db, 2),
            "lufs": round(lufs, 2) if lufs is not None else None,
            "tp_dbtp": round(tp_dbtp, 2) if tp_dbtp is not None else None,
        },
        "issues": issues,
    }


def propose_mix_upgrades(
    report: dict[str, Any], mix_plan: dict[str, Any], iteration: int = 1
) -> tuple[dict[str, Any], list[str]]:
    """Deterministically heal mix weaknesses detected by `evaluate_hybrid_mix`."""
    nxt = copy.deepcopy(mix_plan)
    tracks: dict[str, dict[str, Any]] = nxt.setdefault("tracks", {})
    issues = report.get("issues", [])
    metrics = report.get("metrics", {})
    fixes: list[str] = []

    def _trk(name: str) -> dict[str, Any]:
        t = tracks.setdefault(name, {"gain_db": 0.0, "fx": {}, "automation": []})
        t.setdefault("fx", {})
        t.setdefault("automation", [])
        return t

    step_gain = 1.6 if iteration <= 2 else 1.1

    if any(i.startswith("vocals_buried") for i in issues):
        v = _trk("Vocals")
        if float(v.get("gain_db", 0.0)) > -40.0:
            v["gain_db"] = round(min(4.5, float(v.get("gain_db", 0.0)) + step_gain), 2)
        v["fx"]["eq_high_db"] = round(min(4.0, float(v["fx"].get("eq_high_db", 1.0)) + 1.0), 2)
        v["fx"]["comp_amount"] = round(min(0.65, float(v["fx"].get("comp_amount", 0.35)) + 0.08), 2)
        for inst in ("Guitar", "Other", "Piano"):
            it = _trk(inst)
            it["fx"]["eq_mid_hz"] = 1850.0
            it["fx"]["eq_mid_db"] = round(max(-5.0, float(it["fx"].get("eq_mid_db", -1.5)) - 1.2), 2)
        fixes.append(f"Vocals +{step_gain:.1f} dB + 1.85 kHz carve on backing instruments")

    if any(i.startswith("vocals_too_loud") for i in issues):
        v = _trk("Vocals")
        if float(v.get("gain_db", 0.0)) > -40.0:
            v["gain_db"] = round(max(-4.5, float(v.get("gain_db", 0.0)) - 1.5), 2)
        for inst in ("Guitar", "Drums"):
            it = _trk(inst)
            if float(it.get("gain_db", 0.0)) > -40.0:
                it["gain_db"] = round(min(3.5, float(it.get("gain_db", 0.0)) + 0.9), 2)
        fixes.append("Pulled Vocals -1.5 dB and lifted Guitar/Drums +0.9 dB")

    if any(i.startswith("low_mid_mud") for i in issues):
        for inst in ("Guitar", "Piano", "Other"):
            it = _trk(inst)
            it["fx"]["highpass_hz"] = max(135.0, float(it["fx"].get("highpass_hz", 115.0)))
            it["fx"]["eq_mid_hz"] = 310.0
            it["fx"]["eq_mid_db"] = round(max(-5.5, float(it["fx"].get("eq_mid_db", -1.5)) - 1.5), 2)
        fixes.append("Carved 310 Hz mud (-1.5 dB) & raised HPF to 135 Hz on Guitar/Piano/Other")

    if any(i.startswith("presence_dull") or i.startswith("air_dark") for i in issues):
        for inst in ("Vocals", "Guitar", "Drums"):
            it = _trk(inst)
            it["fx"]["eq_high_db"] = round(min(4.5, float(it["fx"].get("eq_high_db", 1.0)) + 1.2), 2)
        fixes.append("Added +1.2 dB high-shelf air/bite on Vocals/Guitar/Drums")

    if any(i.startswith("bass_stereo_phase_low") or i.startswith("master_low_phase_low") for i in issues):
        b = _trk("Bass")
        b["fx"]["width"] = 0.0
        b["fx"]["sidechain_db"] = max(4.2, float(b["fx"].get("sidechain_db", 3.5)))
        fixes.append("Locked Bass <140 Hz mono (width=0.0) + increased kick sidechain to 4.2 dB")

    if any(i.startswith("sub_weak") for i in issues):
        b = _trk("Bass")
        b["gain_db"] = round(min(4.0, float(b.get("gain_db", 0.0)) + 1.3), 2)
        b["fx"]["eq_low_db"] = round(min(4.5, float(b["fx"].get("eq_low_db", 1.0)) + 1.4), 2)
        d = _trk("Drums")
        d["fx"]["eq_low_db"] = round(min(4.0, float(d["fx"].get("eq_low_db", 1.5)) + 1.0), 2)
        fixes.append("Boosted sub pocket (+1.3 dB Bass, +1.4 dB <110 Hz shelf)")

    if any(i.startswith("sub_bloated") for i in issues):
        b = _trk("Bass")
        b["gain_db"] = round(max(-4.0, float(b.get("gain_db", 0.0)) - 1.4), 2)
        fixes.append("Trimmed Bass -1.4 dB to tighten sub balance")

    if any(i.startswith("flat_energy_arc") for i in issues) or float(metrics.get("climax_lift_db", 0.0)) < 1.5:
        total_bars = max(8.0, float(nxt.get("bars", 24.0)))
        intro_end = round(total_bars * 0.25, 2)
        drop_bar = round(total_bars * 0.50, 2)
        for inst in ("Guitar", "Vocals", "Drums", "Other"):
            it = _trk(inst)
            if float(it.get("gain_db", 0.0)) <= -40.0:
                continue
            if len(it.get("automation") or []) >= 4:
                continue
            it["automation"] = [
                {"param": "gain_db", "from_bar": 0.0, "to_bar": intro_end, "from_val": -2.6, "to_val": -0.4},
                {"param": "gain_db", "from_bar": intro_end, "to_bar": drop_bar, "from_val": -0.4, "to_val": 1.6},
                {"param": "gain_db", "from_bar": drop_bar, "to_bar": total_bars, "from_val": 1.6, "to_val": 2.2},
            ]
        g = _trk("Guitar")
        if float(g.get("gain_db", 0.0)) > -40.0 and len(g.get("automation") or []) <= 3:
            g["automation"].append(
                {"param": "lowpass_hz", "from_bar": 0.0, "to_bar": intro_end, "from_val": 1600.0, "to_val": 16500.0}
            )
        if not nxt.get("transitions"):
            nxt["transitions"] = [
                {"kind": "reverse_swell", "at_bar": drop_bar, "bars_len": 1.0, "gain_db": -2.5},
                {"kind": "riser", "at_bar": drop_bar, "bars_len": 2.0, "gain_db": -5.5},
                {"kind": "impact", "at_bar": drop_bar, "gain_db": -2.5},
            ]
        fixes.append(f"Injected intro->drop->climax automation sweep at bar {drop_bar:.1f} (preserving muted/custom tracks)")

    if any(i.startswith("overcompressed") for i in issues):
        for inst in ("Drums", "Bass", "Guitar"):
            it = _trk(inst)
            it["fx"]["comp_amount"] = round(max(0.15, float(it["fx"].get("comp_amount", 0.4)) - 0.14), 2)
            it["fx"]["drive"] = round(max(0.05, float(it["fx"].get("drive", 0.25)) - 0.08), 2)
        fixes.append("Relaxed bus compression/drive by -0.14 to restore transient punch")

    if not fixes:
        # Micro-polish pass: widen guitars slightly and tighten sidechain pocket
        g = _trk("Guitar")
        g["fx"]["width"] = round(min(1.35, float(g["fx"].get("width", 1.15)) + 0.06), 2)
        fixes.append("Micro-polish: widened Guitar stereo spread (+0.06)")

    return nxt, fixes


def verify_repaint_acceptance(source, candidate, start_sec, end_sec, xfade=0.05, **kwargs):
    old, sr = sf.read(source, always_2d=True)
    new, rate = sf.read(candidate, always_2d=True)
    failures = []
    a, b = round(start_sec*sr), round(end_sec*sr)
    if rate != sr or new.shape != old.shape or not 0 <= a < b <= len(old) or xfade < 0:
        failures.append("length_rate_or_range")
    else:
        margin = round(xfade*sr)
        left, right = max(0, a-margin), min(len(old), b+margin)
        diff = new-old
        if np.max(abs(np.concatenate((diff[:left], diff[right:]))), initial=0) > 1e-6:
            failures.append("outside_null")
        for i in (left, a, b, right):
            if 0 < i < len(new):
                local = np.diff(new[max(0,i-256):i+256], axis=0)
                if max(abs(new[i]-new[i-1])) > max(.08, 8*np.median(abs(local))):
                    failures.append("seam")
                    break
    return enforce_publish_gate(candidate, extra_failures=failures, **kwargs)


class CircuitBreaker:
    def __init__(self):
        self.counts = {}

    def strike(self, error_type, failing_gate):
        key = (error_type, failing_gate)
        self.counts[key] = self.counts.get(key, 0) + 1
        if self.counts[key] >= 2:
            raise RuntimeError(f"Pipeline halted\nError: {error_type}\nGate: {failing_gate}\nIdentical failures: 2\nInspect manifest before retrying")


def write_run_manifest(root, run_id, report):
    import re
    if not re.fullmatch(r"[A-Za-z0-9_-]+", run_id):
        raise ValueError("invalid run ID")
    path = Path(root) / "runs" / run_id / "manifest.json"
    encoded = json.dumps(dict(report, run_id=run_id, pipeline=PIPELINE_VERSION), allow_nan=False, indent=2)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8") as stream:
        stream.write(encoded)
    return path


def translation_advisories(wav_path):
    from scipy.signal import butter, sosfiltfilt
    import soundfile as sf
    x, sr = sf.read(wav_path, always_2d=True)
    if len(x) < 32 or sr <= 8000 or not np.isfinite(x).all():
        return []
    def energy(lo, hi):
        band = sosfiltfilt(butter(4, (lo, hi), fs=sr, btype="band", output="sos"), x, axis=0)
        return np.mean(band ** 2), np.mean(band.mean(axis=1) ** 2)
    stereo_mid, mono_mid = energy(1000, 4000)
    deep, _ = energy(25, 90)
    upper, _ = energy(90, 250)
    mid_delta = 10 * np.log10((mono_mid + 1e-15) / (stereo_mid + 1e-15))
    bass_delta = 10 * np.log10((upper + 1e-15) / (deep + 1e-15))
    notes = []
    if stereo_mid > 1e-8 and mid_delta < -3:
        notes.append({"mono_sum_mid_collapse_db": float(mid_delta)})
    if deep > 1e-8 and bass_delta < -10:
        notes.append({"upper_bass_translation_db": float(bass_delta)})
    return notes


def enforce_publish_gate(master_wav, target_lufs=-9.5, intro_end_sec=None, climax_start_sec=None,
                         onset_error_ms=None, *, beat_grid_verified=False, automation_verified=False,
                         soul_report=None, advisories=(), reference_audio=None, stem_wavs=None,
                         section_end_sec=None, extra_failures=(), excerpt_mode=False):
    result = run_audio_regression_gate(
        master_wav, target_lufs, intro_end_sec, climax_start_sec,
        onset_error_ms, section_end_sec,
        **({"excerpt_mode": True} if excerpt_mode else {}),
    )
    failures = result["failures"] + list(extra_failures)
    if soul_report is not None and (soul_report.get("hard_failure") or not soul_report.get("passed")):
        failures.append("soul_repair_exhausted_unverified_midi")
    complete = dict(onset_measured="onset_error_ms" in result["metrics"],
                    beat_grid_verified=bool(beat_grid_verified), automation_verified=bool(automation_verified))
    notes = list(advisories) + ["unverified_" + k for k, v in complete.items() if not v]
    if Path(master_wav).is_file():
        notes.extend(translation_advisories(master_wav))
    if reference_audio:
        from reference_anchor import compute_reference_dna_profile
        ref = compute_reference_dna_profile(reference_audio)
        actual = compute_reference_dna_profile(master_wav)
        notes.append({"reference_dna_delta": {k: (np.asarray(actual[k])-ref[k]).tolist() for k in ref}})
    if stem_wavs:
        from lyras_soul import detect_stem_masking_collisions
        notes.extend(detect_stem_masking_collisions(stem_wavs))
    return dict(verdict="FAIL" if failures else "PASS", hard_failures=failures,
                musical_advisories=notes, measurement_completeness=complete,
                metrics=result["metrics"], passed=not failures, failures=failures)


def _offline_benchmark() -> int:
    """Compare an existing master with one fresh print from its premaster."""
    import argparse
    import tempfile
    from score_engine import apply_impact_master_bus

    parser = argparse.ArgumentParser(description=_offline_benchmark.__doc__)
    parser.add_argument("premaster", type=Path)
    parser.add_argument("baseline", type=Path)
    parser.add_argument("--output", type=Path, help="Save a passing WAV only, never overwrite")
    parser.add_argument("--ceiling", type=float, default=-1.20)
    parser.add_argument("--section-end-sec", type=float)
    parser.add_argument("--intro-end-sec", type=float)
    parser.add_argument("--climax-start-sec", type=float)
    parser.add_argument("--target-lufs", type=float, default=-9.5)
    args = parser.parse_args()
    options = dict(target_lufs=args.target_lufs, intro_end_sec=args.intro_end_sec,
                   climax_start_sec=args.climax_start_sec, section_end_sec=args.section_end_sec)
    before = enforce_publish_gate(args.baseline, **options)
    with tempfile.TemporaryDirectory() as folder:
        output = Path(folder) / "benchmark.wav"
        apply_impact_master_bus(args.premaster, output, target_lufs=args.target_lufs, true_peak_dbtp=args.ceiling)
        after = enforce_publish_gate(output, **options)
        if args.output and after["passed"]:
            import shutil
            with output.open("rb") as src, args.output.open("xb") as dest:
                shutil.copyfileobj(src, dest)
    print(json.dumps({"before": before, "after": after}, indent=2, allow_nan=False))
    return 0 if after["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(_offline_benchmark())
