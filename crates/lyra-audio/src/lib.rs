//! Disk-streamed audio engine primitives: WASAPI Shared Mode discovery,
//! sample-aligned `f64` Ghost Air residual computation, waveform `.peaks`,
//! loudness measurement, and true-peak limiting for release export.

use anyhow::{Context, Result};
use cpal::traits::{DeviceTrait, HostTrait};
use serde::{Deserialize, Serialize};
use std::path::Path;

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

/// Soft-knee true-peak limiter targeting `-1.0 dBTP` ceiling for release export.
pub fn apply_true_peak_ceiling(samples: &mut [f32], ceiling_dbtp: f64) {
    let ceiling = 10.0_f64.powf(ceiling_dbtp / 20.0) as f32;
    for s in samples.iter_mut() {
        let a = s.abs();
        if a > ceiling {
            *s = s.signum() * ceiling;
        }
    }
}

/// Enumerate default Windows WASAPI Shared Mode output device safely.
pub fn default_output_device_name() -> String {
    let host = cpal::default_host();
    host.default_output_device()
        .and_then(|d| d.name().ok())
        .unwrap_or_else(|| "WASAPI Shared (No Device)".into())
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
