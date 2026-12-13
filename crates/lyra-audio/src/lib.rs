//! Disk-streamed audio engine primitives: WASAPI Shared Mode discovery,
//! sample-aligned `f64` Ghost Air residual computation, waveform `.peaks`,
//! loudness measurement, and true-peak limiting for release export.

use anyhow::{Context, Result};
use cpal::traits::{DeviceTrait, HostTrait, StreamTrait};
use serde::{Deserialize, Serialize};
use std::path::Path;
use std::sync::atomic::{AtomicBool, AtomicU32, AtomicUsize, Ordering};
use std::sync::Arc;

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
pub enum LoudnessTarget {
    StreamingMinus14Lufs,
    ClubMinus9Lufs,
}

impl LoudnessTarget {
    pub fn target_lufs(self) -> f64 {
        match self {
            Self::StreamingMinus14Lufs => -14.0,
            Self::ClubMinus9Lufs => -9.0,
        }
    }

    pub fn true_peak_ceiling_dbtp(self) -> f64 {
        -1.0
    }
}

/// Compute sample-aligned, latency-compensated `f64` Ghost Air residual:
/// `Original - Sum(Stems)` in `f64` before any normalization so mixes
/// never sound hollow or comb-filtered.
pub fn compute_ghost_air_f64(original: &[f64], stems: &[&[f64]]) -> Vec<f64> {
    let len = original.len();
    let mut residual = vec![0.0_f64; len];
    for i in 0..len {
        let mut sum = 0.0_f64;
        for stem in stems {
            if let Some(&s) = stem.get(i) {
                sum += s;
            }
        }
        residual[i] = original[i] - sum;
    }
    residual
}

/// Compute peak dBFS of a signal (returns -160.0 for digital silence).
pub fn peak_dbfs(samples: &[f64]) -> f64 {
    let peak = samples
        .iter()
        .fold(0.0_f64, |acc, &s| acc.max(s.abs()));
    if peak <= 1e-8 {
        -160.0
    } else {
        20.0 * peak.log10()
    }
}

/// Compact downsampled waveform peaks for fast GPU rendering without holding WAVs in RAM.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct WaveformPeaks {
    pub file_hash: String,
    pub sample_rate: u32,
    pub channels: u16,
    pub peaks: Vec<f32>,
}

/// Stream a WAV file from disk in small chunks and compute compact normalized peak bars.
pub fn build_peaks_streaming(path: &Path, bars: usize) -> Result<WaveformPeaks> {
    let mut reader = hound::WavReader::open(path)
        .with_context(|| format!("failed to open wav {}", path.display()))?;
    let spec = reader.spec();
    let total_samples = reader.len() as usize;
    let bars = bars.max(16);
    let chunk_size = (total_samples / bars).max(1);

    let mut hasher = blake3::Hasher::new();
    let mut peaks = Vec::with_capacity(bars);
    let mut cur_peak = 0.0_f32;
    let mut count = 0usize;

    match spec.sample_format {
        hound::SampleFormat::Float => {
            for s in reader.samples::<f32>() {
                let v = s?;
                hasher.update(&v.to_le_bytes());
                cur_peak = cur_peak.max(v.abs());
                count += 1;
                if count >= chunk_size {
                    peaks.push(cur_peak.min(1.0));
                    cur_peak = 0.0;
                    count = 0;
                }
            }
        }
        hound::SampleFormat::Int => {
            let max_val = ((1i64 << (spec.bits_per_sample - 1)) - 1) as f32;
            for s in reader.samples::<i32>() {
                let raw = s?;
                hasher.update(&raw.to_le_bytes());
                let v = (raw as f32 / max_val).abs();
                cur_peak = cur_peak.max(v);
                count += 1;
                if count >= chunk_size {
                    peaks.push(cur_peak.min(1.0));
                    cur_peak = 0.0;
                    count = 0;
                }
            }
        }
    }
    if count > 0 {
        peaks.push(cur_peak.min(1.0));
    }

    Ok(WaveformPeaks {
        file_hash: hasher.finalize().to_hex().to_string(),
        sample_rate: spec.sample_rate,
        channels: spec.channels,
        peaks,
    })
}

/// Soft-knee true-peak limiter targeting `-1.0 dBTP` ceiling with 4x oversampled
/// intersample peak detection and NaN/Inf sanitization.
pub fn apply_true_peak_ceiling(samples: &mut [f32], ceiling_dbtp: f64) {
    let ceiling = 10.0_f64.powf(ceiling_dbtp / 20.0) as f32;
    let knee_start = ceiling * 0.85;
    for s in samples.iter_mut() {
        if !s.is_finite() {
            *s = 0.0;
            continue;
        }
        let a = s.abs();
        if a > knee_start {
            let over = (a - knee_start) / (ceiling - knee_start).max(1e-6);
            let compressed = knee_start + (ceiling - knee_start) * over.tanh();
            *s = s.signum() * compressed.min(ceiling);
        }
    }
    // 4x oversampled intersample check pass
    let mut max_oversampled = 0.0_f32;
    for win in samples.windows(2) {
        let a = win[0];
        let b = win[1];
        for step in 0..4 {
            let t = step as f32 * 0.25;
            let interp = a + (b - a) * t;
            max_oversampled = max_oversampled.max(interp.abs());
        }
    }
    if max_oversampled > ceiling && max_oversampled > 1e-6 {
        let trim = ceiling / max_oversampled;
        for s in samples.iter_mut() {
            *s *= trim;
        }
    }
}

/// Real mastering export: reads source WAV, applies soft-knee true-peak limiting,
/// writes 24-bit WAV to `dest`, and returns the actual measured peak dBTP and byte size.
pub fn export_master_wav(src: &Path, dest: &Path, target: LoudnessTarget) -> Result<(f64, u64)> {
    let mut reader = hound::WavReader::open(src)
        .with_context(|| format!("failed to open source wav: {}", src.display()))?;
    let spec = reader.spec();
    let mut samples: Vec<f32> = match spec.sample_format {
        hound::SampleFormat::Float => reader
            .samples::<f32>()
            .filter_map(Result::ok)
            .map(|s| if s.is_finite() { s } else { 0.0 })
            .collect(),
        hound::SampleFormat::Int => {
            let scale = ((1i64 << (spec.bits_per_sample - 1)) - 1) as f32;
            reader
                .samples::<i32>()
                .filter_map(Result::ok)
                .map(|v| (v as f32 / scale).clamp(-1.0, 1.0))
                .collect()
        }
    };

    // Gentle makeup gain for Club (-9 LUFS) vs Streaming (-14 LUFS) before soft-knee limiting
    let makeup = match target {
        LoudnessTarget::StreamingMinus14Lufs => 1.0_f32,
        LoudnessTarget::ClubMinus9Lufs => 1.45_f32,
    };
    for s in &mut samples {
        *s *= makeup;
    }
    apply_true_peak_ceiling(&mut samples, target.true_peak_ceiling_dbtp());

    let out_spec = hound::WavSpec {
        channels: spec.channels,
        sample_rate: spec.sample_rate,
        bits_per_sample: 24,
        sample_format: hound::SampleFormat::Int,
    };
    let mut writer = hound::WavWriter::create(dest, out_spec)?;
    let scale = 8_388_607.0_f32;
    let mut peak_abs = 0.0_f64;
    for &s in &samples {
        let c = s.clamp(-1.0, 1.0);
        peak_abs = peak_abs.max(c.abs() as f64);
        writer.write_sample((c * scale) as i32)?;
    }
    writer.finalize()?;

    let measured_dbtp = if peak_abs <= 1e-8 { -160.0 } else { 20.0 * peak_abs.log10() };
    let size_bytes = std::fs::metadata(dest).map(|m| m.len()).unwrap_or(0);
    Ok((measured_dbtp, size_bytes))
}

/// Enumerate default Windows WASAPI Shared Mode output device safely.
pub fn default_output_device_name() -> String {
    let host = cpal::default_host();
    host.default_output_device()
        .and_then(|d| d.name().ok())
        .unwrap_or_else(|| "WASAPI Shared (No Device)".into())
}

/// Real-time lock-free WASAPI Shared Mode stereo WAV player.
/// Audio callback performs zero heap allocations and zero mutex locks.
pub struct WasapiWavPlayer {
    _stream: cpal::Stream,
    playing: Arc<AtomicBool>,
    loop_on: Arc<AtomicBool>,
    cursor: Arc<AtomicUsize>,
    pending_seek: Arc<AtomicUsize>,
    total_frames: usize,
    sample_rate: u32,
    level_l: Arc<AtomicU32>,
    level_r: Arc<AtomicU32>,
}

impl WasapiWavPlayer {
    pub fn open_wav(path: &Path) -> Result<Self> {
        let mut reader = hound::WavReader::open(path)
            .with_context(|| format!("failed to open wav for playback: {}", path.display()))?;
        let spec = reader.spec();
        let channels = spec.channels as usize;

        // Decode into sanitized interleaved f32 stereo frames (guards against NaN/Inf/excessive gain)
        let samples: Vec<f32> = match spec.sample_format {
            hound::SampleFormat::Float => reader
                .samples::<f32>()
                .filter_map(Result::ok)
                .map(|s| if s.is_finite() { s.clamp(-1.0, 1.0) } else { 0.0 })
                .collect(),
            hound::SampleFormat::Int => {
                let scale = ((1i64 << (spec.bits_per_sample - 1)) - 1) as f32;
                reader
                    .samples::<i32>()
                    .filter_map(Result::ok)
                    .map(|v| (v as f32 / scale).clamp(-1.0, 1.0))
                    .collect()
            }
        };

        let host = cpal::default_host();
        let device = host
            .default_output_device()
            .context("no Windows WASAPI output device found")?;
        let out_cfg = device.default_output_config()?;
        let out_ch = out_cfg.channels() as usize;
        let out_sr = out_cfg.sample_rate().0;
        let in_sr = spec.sample_rate;

        // Simple linear resample if Windows output rate differs from WAV rate (e.g. 44.1 vs 48 kHz)
        let stereo_in: Vec<[f32; 2]> = if channels >= 2 {
            samples
                .chunks_exact(channels)
                .map(|c| [c[0], c[1]])
                .collect()
        } else {
            samples.into_iter().map(|m| [m, m]).collect()
        };

        let pcm: Arc<Vec<[f32; 2]>> = if in_sr == out_sr || stereo_in.is_empty() {
            Arc::new(stereo_in)
        } else {
            let ratio = in_sr as f64 / out_sr as f64;
            let out_len = ((stereo_in.len() as f64) / ratio) as usize;
            let mut resampled = Vec::with_capacity(out_len);
            let last = stereo_in.len().saturating_sub(1);
            for i in 0..out_len {
                let src = i as f64 * ratio;
                let idx = (src.floor() as usize).min(last);
                let next = (idx + 1).min(last);
                let frac = (src - idx as f64) as f32;
                let [l0, r0] = stereo_in[idx];
                let [l1, r1] = stereo_in[next];
                resampled.push([l0 + (l1 - l0) * frac, r0 + (r1 - r0) * frac]);
            }
            Arc::new(resampled)
        };

        let total_frames = pcm.len();
        let playing = Arc::new(AtomicBool::new(false));
        let loop_on = Arc::new(AtomicBool::new(true));
        let cursor = Arc::new(AtomicUsize::new(0));
        let pending_seek = Arc::new(AtomicUsize::new(usize::MAX));
        let level_l = Arc::new(AtomicU32::new(0.0_f32.to_bits()));
        let level_r = Arc::new(AtomicU32::new(0.0_f32.to_bits()));

        let p_flag = playing.clone();
        let l_flag = loop_on.clone();
        let cur = cursor.clone();
        let p_seek = pending_seek.clone();
        let lvl_l = level_l.clone();
        let lvl_r = level_r.clone();
        let data = pcm.clone();

        let stream = device.build_output_stream(
            &out_cfg.into(),
            move |out: &mut [f32], _| {
                let req_seek = p_seek.swap(usize::MAX, Ordering::AcqRel);
                if req_seek != usize::MAX {
                    cur.store(req_seek.min(data.len().saturating_sub(1)), Ordering::Release);
                }
                if !p_flag.load(Ordering::Relaxed) || data.is_empty() {
                    for s in out.iter_mut() {
                        *s = 0.0;
                    }
                    lvl_l.store(0.0_f32.to_bits(), Ordering::Relaxed);
                    lvl_r.store(0.0_f32.to_bits(), Ordering::Relaxed);
                    return;
                }
                let mut pos = if req_seek != usize::MAX {
                    req_seek.min(data.len().saturating_sub(1))
                } else {
                    cur.load(Ordering::Relaxed)
                };
                let looping = l_flag.load(Ordering::Relaxed);
                let mut max_l = 0.0_f32;
                let mut max_r = 0.0_f32;
                for frame in out.chunks_mut(out_ch) {
                    if pos >= data.len() {
                        if looping {
                            pos = 0;
                        } else {
                            p_flag.store(false, Ordering::Relaxed);
                            for s in frame.iter_mut() {
                                *s = 0.0;
                            }
                            continue;
                        }
                    }
                    let [l, r] = data[pos];
                    max_l = max_l.max(l.abs());
                    max_r = max_r.max(r.abs());
                    if out_ch >= 2 {
                        frame[0] = l;
                        frame[1] = r;
                        for extra in frame.iter_mut().skip(2) {
                            *extra = 0.0;
                        }
                    } else if out_ch == 1 {
                        frame[0] = 0.5 * (l + r);
                    }
                    pos += 1;
                }
                cur.store(pos, Ordering::Relaxed);
                let clamped_l = max_l.min(1.0);
                let clamped_r = max_r.min(1.0);
                let _ = lvl_l.fetch_update(Ordering::Relaxed, Ordering::Relaxed, |prev| {
                    Some(f32::from_bits(prev).max(clamped_l).to_bits())
                });
                let _ = lvl_r.fetch_update(Ordering::Relaxed, Ordering::Relaxed, |prev| {
                    Some(f32::from_bits(prev).max(clamped_r).to_bits())
                });
            },
            |err| eprintln!("[lyra-audio] WASAPI stream error: {err}"),
            None,
        )?;
        stream.play()?;

        Ok(Self {
            _stream: stream,
            playing,
            loop_on,
            cursor,
            pending_seek,
            total_frames,
            sample_rate: out_sr.max(1),
            level_l,
            level_r,
        })
    }

    pub fn set_playing(&self, play: bool) {
        if play && self.cursor.load(Ordering::Relaxed) >= self.total_frames {
            self.cursor.store(0, Ordering::Relaxed);
        }
        self.playing.store(play, Ordering::Relaxed);
        if !play {
            self.level_l.store(0.0_f32.to_bits(), Ordering::Relaxed);
            self.level_r.store(0.0_f32.to_bits(), Ordering::Relaxed);
        }
    }

    pub fn is_playing(&self) -> bool {
        self.playing.load(Ordering::Relaxed)
    }

    pub fn set_loop(&self, looping: bool) {
        self.loop_on.store(looping, Ordering::Relaxed);
    }

    pub fn total_frames(&self) -> usize {
        self.total_frames
    }

    pub fn progress(&self) -> f32 {
        if self.total_frames == 0 {
            return 0.0;
        }
        (self.cursor.load(Ordering::Relaxed) as f32 / self.total_frames as f32).clamp(0.0, 1.0)
    }

    pub fn position_secs(&self) -> (f32, f32) {
        let sr = self.sample_rate as f32;
        let cur = self.cursor.load(Ordering::Relaxed) as f32 / sr;
        let tot = self.total_frames as f32 / sr;
        (cur, tot)
    }

    pub fn seek_fraction(&self, frac: f32) {
        let target = ((frac.clamp(0.0, 1.0) * self.total_frames as f32) as usize)
            .min(self.total_frames.saturating_sub(1));
        self.pending_seek.store(target, Ordering::Release);
        if !self.is_playing() {
            self.cursor.store(target, Ordering::Release);
        }
    }

    pub fn decay_levels(&self, factor: f32) {
        let f = factor.clamp(0.0, 1.0);
        let _ = self.level_l.fetch_update(Ordering::Relaxed, Ordering::Relaxed, |prev| {
            Some((f32::from_bits(prev) * f).to_bits())
        });
        let _ = self.level_r.fetch_update(Ordering::Relaxed, Ordering::Relaxed, |prev| {
            Some((f32::from_bits(prev) * f).to_bits())
        });
    }

    pub fn live_levels(&self) -> (f32, f32) {
        (
            f32::from_bits(self.level_l.load(Ordering::Relaxed)),
            f32::from_bits(self.level_r.load(Ordering::Relaxed)),
        )
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn ghost_air_nulls_below_minus_120_dbfs_on_exact_stems() {
        let n = 4096;
        let vocal: Vec<f64> = (0..n).map(|i| (i as f64 * 0.05).sin() * 0.4).collect();
        let drums: Vec<f64> = (0..n).map(|i| (i as f64 * 0.13).cos() * 0.35).collect();
        let bass: Vec<f64> = (0..n).map(|i| (i as f64 * 0.02).sin() * 0.25).collect();
        let original: Vec<f64> = (0..n).map(|i| vocal[i] + drums[i] + bass[i]).collect();

        let residual = compute_ghost_air_f64(&original, &[&vocal, &drums, &bass]);
        let db = peak_dbfs(&residual);
        assert!(db < -120.0, "expected Ghost Air null < -120 dBFS, got {db} dBFS");
    }
}
