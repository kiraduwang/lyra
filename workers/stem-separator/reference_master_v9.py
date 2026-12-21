"""Offline stereo mastering for decoded Lyra references."""
from pathlib import Path
import wave

import numpy as np
from scipy import fft, signal

import reference_dna

SR = 48000
BANDS = ("low", "mid", "high")
PCM_SCALE = 1 << 23


def _db(amplitude):
    return float(20 * np.log10(max(float(amplitude), 1e-12)))


def _rms(x):
    return np.sqrt(np.mean(np.square(x), dtype=np.float64))


def _true_peak(x):
    # Include the polyphase FIR support on both sides of each block.
    peak = 0.
    for start in range(0, len(x), SR * 5):
        stop = min(len(x), start + SR * 5)
        left = max(start - 16, 0)
        up = signal.resample_poly(x[left:stop + 16], 4, 1, axis=0)
        peak = max(peak, float(np.abs(up[4*(start-left):4*(stop-left)]).max()))
    return peak


def _filter(x, hz, kind="lowpass", order=4):
    sos = signal.butter(order, hz, btype=kind, fs=SR, output="sos")
    return signal.sosfiltfilt(sos, x, axis=0, padlen=min(len(x)-1, 512))


def _lock_bass(x):
    side = _filter((x[:, 0] - x[:, 1]) * .5, 130, "highpass", 10)
    mid = x.mean(axis=1)
    return np.column_stack((mid + side, mid - side))


def _bass_bins(n):
    return (130 * n + SR - 1) // SR


def _low_corr(x):
    # Parseval correlation of the two AC signals strictly below 130 Hz.
    lo = fft.rfft(x, axis=0)[1:_bass_bins(len(x))]
    power = np.sum(np.abs(lo)**2, axis=0)
    if power.max() <= (len(x) / PCM_SCALE)**2:
        return 1.  # No measurable bass above the quantization floor.
    if power.min() == 0:
        return 0.
    return float(np.clip(np.vdot(lo[:, 0], lo[:, 1]).real / np.sqrt(power.prod()), -1, 1))


def _split(x):
    low = _filter(x, 140)
    high = x - _filter(x, 4000)
    return low, x - low - high, high


def _measure(x):
    rms = _db(_rms(x))
    peak = _db(_true_peak(x))
    energy = np.array([_rms(b)**2 for b in _split(x)])
    energy /= max(float(energy.sum()), 1e-24)
    return dict(rms_dbfs=rms, true_peak_dbtp=peak, crest_db=peak-rms,
                low_mono_corr=_low_corr(x), spectral_tilt=dict(zip(BANDS, energy.tolist())))


def _match(x, dna):
    gains = dict.fromkeys(BANDS, 0.)
    if dna is None:
        return x, gains
    signature = dna.get("sound_signature", dna)
    master = signature.get("master", signature)
    tilt = master.get("spectral_tilt", master)
    target = np.array([tilt[k] for k in BANDS], dtype=float)
    if not np.isfinite(target).all() or np.any(target < 0) or target.sum() <= 0:
        raise ValueError("Expected nonnegative spectral energy fractions")
    target /= target.sum()
    parts = _split(x)
    energy = np.array([_rms(b)**2 for b in parts])
    energy /= max(float(energy.sum()), 1e-24)
    delta = 10 * np.log10(np.maximum(target, 1e-12) / np.maximum(energy, 1e-12))
    gains = dict(zip(BANDS, np.clip(delta, -4, 4).tolist()))
    return sum(part * 10**(gains[k]/20) for k, part in zip(BANDS, parts)), gains


def _saturate(x, target, ceiling):
    rms = _rms(x)
    if rms < 1e-12:
        return np.zeros_like(x)
    drive = target / rms
    for _ in range(6):
        y = ceiling * np.tanh(x * (drive / ceiling))
        ratio = target / max(_rms(y), 1e-12)
        if abs(ratio - 1) < .001:
            break
        drive *= min(ratio, 2.)
    # Nonlinear processing can regenerate difference tones below the crossover.
    side = fft.rfft((y[:, 0] - y[:, 1]) * .5)
    side[:_bass_bins(len(y))] = 0
    side = fft.irfft(side, n=len(y))
    mid = y.mean(axis=1)
    return np.column_stack((mid + side, mid - side))


def match_master_to_reference(input_wav, out_wav, *, target_dna=None,
                              target_rms_dbfs=-10.0, ceiling_dbtp=-1.0) -> dict:
    """Match normalized band energies and enforce the ceiling on actual PCM values."""
    if not np.isfinite([target_rms_dbfs, ceiling_dbtp]).all() or ceiling_dbtp > 0:
        raise ValueError("Expected finite levels and a nonpositive PCM ceiling")
    x, rate = reference_dna.read_wav_stereo(Path(input_wav))
    x = np.asarray(x, dtype=np.float32)
    if not x.size or not np.isfinite(x).all():
        raise ValueError("Empty or non-finite audio")
    if rate != SR:
        x = signal.resample_poly(x, SR, rate, axis=0)
    x = x.astype(np.float64)
    before = _measure(x)
    x, gains = _match(_lock_bass(x), target_dna)
    ceiling = 10**(ceiling_dbtp / 20)
    if ceiling <= 4 / PCM_SCALE:
        raise ValueError("Ceiling too low for 24-bit PCM")
    target = 10**(np.clip(target_rms_dbfs, -16, -8) / 20)
    y = _saturate(x, target, ceiling)
    # Reserve four PCM steps for rounding and interpolation, then verify.
    y *= min(1., (ceiling - 4 / PCM_SCALE) / max(_true_peak(y), 1e-12))
    pcm = np.rint(y * PCM_SCALE).astype("<i4")
    after = _measure(pcm / PCM_SCALE)
    passed = after["true_peak_dbtp"] <= ceiling_dbtp
    if not passed:
        raise ValueError("PCM true peak exceeds ceiling")
    out = Path(out_wav)
    out.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(out), "wb") as stream:
        stream.setparams((2, 3, SR, 0, "NONE", "not compressed"))
        stream.writeframes(pcm.view(np.uint8).reshape(-1, 4)[:, :3].tobytes())
    return dict(out_wav=str(out), before=before, after=after,
                applied_band_gains_db=gains, passed_true_peak=passed)
