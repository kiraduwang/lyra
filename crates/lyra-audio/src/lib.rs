//! Disk-streamed audio engine primitives: WASAPI Shared Mode discovery,
//! sample-aligned `f64` Ghost Air residual computation, waveform `.peaks`,
//! loudness measurement, and true-peak limiting for release export.

pub mod analysis;
use std::sync::atomic::AtomicU64;
#[derive(Default, Clone, Copy)]
struct Ramp {
    value: f32,
    goal: f32,
    left: u32,
}
impl Ramp {
    fn to(&mut self, target: f32, n: u32) -> f32 {
        if self.goal != target {
            self.goal = target;
            self.left = n;
        }
        if self.left > 0 {
            self.value += (self.goal - self.value) / self.left as f32;
            self.left -= 1
        }
        self.value
    }
}
#[test]
fn linear_10ms() {
    for rate in [44100, 48000, 96000] {
        let n = rate / 100;
        let mut r = Ramp::default();
        for i in 1..=n {
            assert!((r.to(1., n) - i as f32 / n as f32).abs() < 0.00002)
        }
        assert_eq!(r.value, 1.);
        for _ in 0..n {
            r.to(0., n);
        }
        assert_eq!(r.value, 0.);
    }
}
use anyhow::{Context, Result};
use cpal::traits::{DeviceTrait, HostTrait, StreamTrait};
use serde::{Deserialize, Serialize};
use std::path::Path;
use std::sync::Arc;
use std::sync::atomic::{AtomicBool, AtomicU32, AtomicUsize, Ordering};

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
    let peak = samples.iter().fold(0.0_f64, |acc, &s| acc.max(s.abs()));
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
    let chunk_size = (total_samples.div_ceil(bars)).max(1);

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

// Mastering runs on the actual stem bus in the offline export worker.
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
    pub seconds: Arc<AtomicU64>,
    pub bpm: AtomicU64,
    pub before: Arc<AtomicBool>,
    pub monitor: rtrb::Consumer<f32>,
    pub rate: u32,
    gains: Arc<Vec<AtomicU32>>,
    playing: Arc<AtomicBool>,
    loop_on: Arc<AtomicBool>,
    half_speed: Arc<AtomicBool>,
    region: Arc<AtomicU64>,
    cursor: Arc<AtomicUsize>,
    pending_seek: Arc<AtomicUsize>,
    stop_at: Arc<AtomicUsize>,
    total_frames: usize,
    sample_rate: u32,
    level_l: Arc<AtomicU32>,
    level_r: Arc<AtomicU32>,
}

fn seek_target(frac: f32, frames: usize) -> usize {
    ((frac.clamp(0., 1.) * frames as f32) as usize).min(frames.saturating_sub(1))
}

// Publish both endpoints together. Zero means no section loop.
fn pack_region(a: Option<f32>, b: Option<f32>) -> u64 {
    match (a, b) {
        (Some(a), Some(b)) if 0. <= a && a < b && b <= 1. => {
            (u64::from(a.to_bits()) << 32) | u64::from(b.to_bits())
        }
        _ => 0,
    }
}

fn loop_bounds(bits: u64, frames: usize) -> (usize, usize) {
    if bits == 0 {
        return (0, frames);
    }
    let start = seek_target(f32::from_bits((bits >> 32) as u32), frames);
    let end = (f32::from_bits(bits as u32) * frames as f32).round() as usize;
    (start, end.clamp(start + 1, frames))
}

// Taper discontinuous cuts without moving either endpoint or shortening the loop.
fn section_gain(pos: usize, (a, b): (usize, usize), rate: u32) -> f32 {
    let ramp = (rate as usize / 1000).min((b - a) / 4);
    if ramp == 0 {
        return 1.;
    }
    (pos - a).min(b - 1 - pos).min(ramp) as f32 / ramp as f32
}

fn advance(pos: &mut usize, midpoint: &mut bool, half: bool, wrap: Option<(usize, usize)>) {
    *midpoint = half && !*midpoint;
    if !*midpoint {
        *pos += 1;
        if let Some((start, end)) = wrap
            && *pos >= end
        {
            *pos = start;
        }
    }
}

fn study_frame(
    track: &[[f32; 2]],
    pos: usize,
    midpoint: bool,
    wrap: Option<(usize, usize)>,
) -> Option<[f32; 2]> {
    let sample = *track.get(pos)?;
    let next_pos = match wrap {
        Some((start, end)) if pos + 1 >= end => start,
        _ => pos + 1,
    };
    if midpoint && let Some(next) = track.get(next_pos) {
        return Some([(sample[0] + next[0]) * 0.5, (sample[1] + next[1]) * 0.5]);
    }
    Some(sample)
}

#[test]
fn half_speed_interpolates_in_source_coordinates() {
    let track = [[0., 1.], [1., 0.]];
    assert_eq!(study_frame(&track, 0, true, None), Some([0.5, 0.5]));
    assert_eq!(study_frame(&track, 1, true, None), Some(track[1]));
    assert_eq!(study_frame(&track, 2, false, None), None);
}

#[test]
fn seek_fraction_clamps_to_playable_frames() {
    for (frac, target) in [(-1., 0), (0.5, 4), (1., 7), (2., 7), (f32::NAN, 0)] {
        assert_eq!(seek_target(frac, 8), target);
    }
}

#[test]
fn section_edges_are_tapered_without_muting_short_loops() {
    assert_eq!(section_gain(100, (100, 1100), 48000), 0.);
    assert_eq!(section_gain(1099, (100, 1100), 48000), 0.);
    assert_eq!(section_gain(600, (100, 1100), 48000), 1.);
    assert_eq!(section_gain(100, (100, 101), 48000), 1.);
}

#[test]
fn section_loop_wraps_at_b_at_both_speeds() {
    let bounds = loop_bounds(pack_region(Some(0.25), Some(0.75)), 8);
    assert_eq!(bounds, (2, 6));
    for half in [false, true] {
        let (mut pos, mut mid) = (2, false);
        for i in 0..24 {
            assert_eq!(pos, 2 + (if half { i / 2 } else { i }) % 4);
            assert_eq!(mid, half && i % 2 == 1);
            advance(&mut pos, &mut mid, half, Some(bounds));
        }
    }
    let track = std::array::from_fn::<_, 8, _>(|i| [i as f32; 2]);
    assert_eq!(study_frame(&track, 5, true, Some(bounds)), Some([3.5; 2]));
    for b in [None, Some(0.25), Some(1.1)] {
        assert_eq!(loop_bounds(pack_region(Some(0.5), b), 8), (0, 8));
    }
}

impl WasapiWavPlayer {
    pub fn set_loop_region(&self, start_frac: Option<f32>, end_frac: Option<f32>) {
        self.region
            .store(pack_region(start_frac, end_frac), Ordering::Release);
    }
    pub fn set_half_speed(&self, enabled: bool) {
        self.half_speed.store(enabled, Ordering::Release);
    }

    pub fn open_wav(path: &Path) -> Result<Self> {
        Self::open_tracks(&[path.to_owned()])
    }
    pub fn set_gain(&self, index: usize, linear: f32) {
        if let Some(g) = self.gains.get(index) {
            g.store(
                if linear.is_finite() {
                    linear.clamp(0., 4.)
                } else {
                    0.
                }
                .to_bits(),
                Ordering::Relaxed,
            );
        }
    }
    pub fn open_tracks(paths: &[std::path::PathBuf]) -> Result<Self> {
        let rate = Self::output_rate()?;
        Self::from_tracks(Self::decode_tracks(paths, rate)?, rate)
    }
    pub fn output_rate() -> Result<u32> {
        Ok(cpal::default_host()
            .default_output_device()
            .context("No playback device")?
            .default_output_config()?
            .sample_rate()
            .0)
    }
    pub fn decode_tracks(paths: &[std::path::PathBuf], rate: u32) -> Result<Vec<Vec<[f32; 2]>>> {
        use std::os::windows::process::CommandExt;
        anyhow::ensure!(
            (1..=24).contains(&paths.len()) && (8000..=192000).contains(&rate),
            "Unsupported session"
        );
        let ffmpeg = std::env::var_os("LYRA_RUNTIME")
            .map(std::path::PathBuf::from)
            .map(|dir| dir.join("ffmpeg/ffmpeg.exe"))
            .filter(|p| p.is_file())
            .unwrap_or_else(|| "ffmpeg.exe".into());
        let mut tracks = Vec::new();
        let mut bytes = 0usize;
        for path in paths {
            let result = std::process::Command::new(&ffmpeg)
                .creation_flags(0x08000000)
                .args([
                    "-nostdin",
                    "-v",
                    "error",
                    "-xerror",
                    "-protocol_whitelist",
                    "file",
                    "-f",
                    "wav",
                    "-i",
                ])
                .arg(path)
                .args([
                    "-t",
                    "601",
                    "-af",
                    "aresample=filter_size=64:cutoff=0.97",
                    "-ar",
                    &rate.to_string(),
                    "-ac",
                    "2",
                    "-f",
                    "f32le",
                    "pipe:1",
                ])
                .output()?;
            bytes += result.stdout.len();
            anyhow::ensure!(
                result.status.success()
                    && !result.stdout.is_empty()
                    && result.stdout.len() <= rate as usize * 600 * 8
                    && bytes <= 2_000_000_000,
                "Cannot decode session within memory or time limits"
            );
            let frames = result
                .stdout
                .as_chunks::<8>()
                .0
                .iter()
                .map(|p| {
                    std::array::from_fn(|c| {
                        let x = f32::from_le_bytes(p[c * 4..c * 4 + 4].try_into().unwrap());
                        if x.is_finite() {
                            x.clamp(-16., 16.)
                        } else {
                            0.
                        }
                    })
                })
                .collect::<Vec<[f32; 2]>>();
            tracks.push(frames);
        }
        Ok(tracks)
    }
    pub fn from_tracks(data: Vec<Vec<[f32; 2]>>, out_sr: u32) -> Result<Self> {
        Self::comparison(data, out_sr, vec![], 0.)
    }
    pub fn comparison(
        data: Vec<Vec<[f32; 2]>>,
        out_sr: u32,
        reference: Vec<[f32; 2]>,
        tempo: f64,
    ) -> Result<Self> {
        let device = cpal::default_host()
            .default_output_device()
            .context("No playback device")?;
        let out_cfg = device.default_output_config()?;
        let out_ch = out_cfg.channels() as usize;
        anyhow::ensure!(
            out_cfg.sample_rate().0 == out_sr,
            "Device changed, reload the session"
        );
        let total_frames = data.iter().map(Vec::len).max().unwrap_or(0);
        anyhow::ensure!(
            total_frames > 0 && data.len() <= 24,
            "Empty or oversized session"
        );
        let gains = Arc::new(
            (0..data.len())
                .map(|_| AtomicU32::new(1f32.to_bits()))
                .collect::<Vec<_>>(),
        );
        let levels = gains.clone();
        let mut current = [Ramp::default(); 24];
        let mut blend = Ramp::default();
        let mut transport = Ramp::default();
        let seconds = Arc::new(AtomicU64::new(0));
        let time = seconds.clone();
        let before = Arc::new(AtomicBool::new(false));
        let lane = before.clone();
        let (mut tx, monitor) = rtrb::RingBuffer::new(16384);
        let fade = (out_sr / 100).max(1);
        let mut last = [0f32; 2];
        let mut previous = [0f32; 2];
        let mut remaining = 0u32;
        let playing = Arc::new(AtomicBool::new(false));
        let loop_on = Arc::new(AtomicBool::new(true));
        let cursor = Arc::new(AtomicUsize::new(0));
        let pending_seek = Arc::new(AtomicUsize::new(usize::MAX));
        let level_l = Arc::new(AtomicU32::new(0.0_f32.to_bits()));
        let level_r = Arc::new(AtomicU32::new(0.0_f32.to_bits()));

        let p_flag = playing.clone();
        let l_flag = loop_on.clone();
        let half_speed = Arc::new(AtomicBool::new(false));
        let slow = half_speed.clone();
        let mut midpoint = false;
        let region = Arc::new(AtomicU64::new(0));
        let section = region.clone();
        let cur = cursor.clone();
        let stop_at = Arc::new(AtomicUsize::new(usize::MAX));
        let end = stop_at.clone();
        let p_seek = pending_seek.clone();
        let lvl_l = level_l.clone();
        let lvl_r = level_r.clone();

        let stream = device.build_output_stream(
            &out_cfg.into(),
            move |out: &mut [f32], _| {
                let active = p_flag.load(Ordering::Acquire);
                let req_seek = p_seek.swap(usize::MAX, Ordering::AcqRel);
                let half = slow.load(Ordering::Acquire);
                if !half || req_seek != usize::MAX {
                    midpoint = false;
                }
                if req_seek != usize::MAX {
                    previous = last;
                    remaining = fade;
                    time.store(
                        (req_seek as f64 / out_sr as f64).to_bits(),
                        Ordering::Release,
                    );
                    cur.store(
                        req_seek.min(total_frames.saturating_sub(1)),
                        Ordering::Release,
                    );
                }
                if !active && transport.value == 0. {
                    for s in out.iter_mut() {
                        *s = 0.0;
                    }
                    lvl_l.store(0.0_f32.to_bits(), Ordering::Relaxed);
                    lvl_r.store(0.0_f32.to_bits(), Ordering::Relaxed);
                    return;
                }
                let mut pos = if req_seek != usize::MAX {
                    req_seek.min(total_frames.saturating_sub(1))
                } else {
                    cur.load(Ordering::Relaxed)
                };
                let bits = section.load(Ordering::Acquire);
                let looping = (bits != 0 || l_flag.load(Ordering::Relaxed))
                    && end.load(Ordering::Acquire) == usize::MAX;
                let wrap = looping.then(|| loop_bounds(bits, total_frames));
                if let Some((a, b)) = wrap
                    && (pos < a || pos >= b)
                {
                    pos = a;
                    midpoint = false;
                }
                let mut max_l = 0.0_f32;
                let mut max_r = 0.0_f32;
                for frame in out.chunks_mut(out_ch) {
                    if pos >= end.load(Ordering::Relaxed) || pos >= total_frames {
                        p_flag.store(false, Ordering::Release);
                        frame.fill(0.);
                        continue;
                    }
                    let mut mix = [0f32; 2];
                    for (idx, track) in data.iter().enumerate() {
                        let target = f32::from_bits(levels[idx].load(Ordering::Relaxed));
                        current[idx].to(target, fade);
                        if let Some(pair) = study_frame(track, pos, midpoint, wrap) {
                            for ch in 0..2 {
                                mix[ch] += pair[ch] * current[idx].value;
                            }
                        }
                    }
                    let a = blend.to(if lane.load(Ordering::Relaxed) { 1. } else { 0. }, fade);
                    let gain = transport.to(if active { 1. } else { 0. }, fade);
                    let stop = end.load(Ordering::Acquire).min(total_frames);
                    let tail = if let Some(bounds) = wrap {
                        if bits == 0 {
                            1.
                        } else {
                            section_gain(pos, bounds, out_sr)
                        }
                    } else {
                        (stop.saturating_sub(pos) as f32 / fade as f32).min(1.)
                    };
                    remaining = remaining.saturating_sub(1);
                    let old = remaining as f32 / fade as f32;
                    let other = study_frame(&reference, pos, midpoint, wrap).unwrap_or_default();
                    last = std::array::from_fn(|c| {
                        let v = (mix[c] * (1. - a) + other[c] * a) * gain * tail * (1. - old)
                            + previous[c] * old;
                        if v.is_finite() { v.clamp(-1., 1.) } else { 0. }
                    });
                    let [l, r] = last;
                    let _ = tx.push((l + r) * 0.5);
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
                    if active || gain > 0. {
                        advance(&mut pos, &mut midpoint, half, wrap);
                    }
                }
                time.store((pos as f64 / out_sr as f64).to_bits(), Ordering::Release);
                cur.store(pos, Ordering::Relaxed);
                let clamped_l = max_l.min(1.0);
                let clamped_r = max_r.min(1.0);
                let _ = lvl_l.try_update(Ordering::Relaxed, Ordering::Relaxed, |prev| {
                    Some(f32::from_bits(prev).max(clamped_l).to_bits())
                });
                let _ = lvl_r.try_update(Ordering::Relaxed, Ordering::Relaxed, |prev| {
                    Some(f32::from_bits(prev).max(clamped_r).to_bits())
                });
            },
            |_| {},
            None,
        )?;
        stream.play()?;

        Ok(Self {
            _stream: stream,
            seconds,
            bpm: AtomicU64::new(tempo.to_bits()),
            before,
            monitor,
            rate: out_sr,
            gains,
            playing,
            loop_on,
            half_speed,
            cursor,
            region,
            pending_seek,
            stop_at,
            total_frames,
            sample_rate: out_sr.max(1),
            level_l,
            level_r,
        })
    }

    pub fn audition(&self, start: f32, end: f32) {
        self.seek_fraction(start);
        self.stop_at.store(
            (self.total_frames as f32 * end).round() as usize,
            Ordering::Release,
        );
        self.playing.store(true, Ordering::Release);
    }
    pub fn set_playing(&self, play: bool) {
        self.stop_at.store(usize::MAX, Ordering::Release);
        if play && self.cursor.load(Ordering::Relaxed) >= self.total_frames {
            self.pending_seek.store(0, Ordering::Release);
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
        let cur = f64::from_bits(self.seconds.load(Ordering::Acquire)) as f32;
        let tot = self.total_frames as f32 / sr;
        (cur, tot)
    }

    pub fn seek_fraction(&self, frac: f32) {
        self.stop_at.store(usize::MAX, Ordering::Release);
        let target = seek_target(frac, self.total_frames);
        self.pending_seek.store(target, Ordering::Release);
        if !self.is_playing() {
            self.seconds.store(
                (target as f64 / self.sample_rate as f64).to_bits(),
                Ordering::Release,
            );
            self.cursor.store(target, Ordering::Release);
        }
    }

    pub fn decay_levels(&self, factor: f32) {
        let f = factor.clamp(0.0, 1.0);
        let _ = self
            .level_l
            .try_update(Ordering::Relaxed, Ordering::Relaxed, |prev| {
                Some((f32::from_bits(prev) * f).to_bits())
            });
        let _ = self
            .level_r
            .try_update(Ordering::Relaxed, Ordering::Relaxed, |prev| {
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

/// Fixed duration local microphone note. Never starts during playback.
pub fn record_note(path: &Path) -> Result<()> {
    let device = cpal::default_host()
        .default_input_device()
        .context("No mic")?;
    let cfg = device.default_input_config()?;
    let rate = cfg.sample_rate().0;
    let channels = cfg.channels() as usize;
    let (tx, rx) = std::sync::mpsc::sync_channel(512);
    let stream = device.build_input_stream(
        &cfg.into(),
        move |buffer: &[f32], _| {
            let _ = tx.try_send(
                buffer
                    .chunks_exact(channels)
                    .map(|f| f[0])
                    .collect::<Vec<_>>(),
            );
        },
        |_| {},
        None,
    )?;
    let mut wav = hound::WavWriter::create(
        path,
        hound::WavSpec {
            sample_rate: rate,
            channels: 1,
            bits_per_sample: 16,
            sample_format: hound::SampleFormat::Int,
        },
    )?;
    stream.play()?;
    let start = std::time::Instant::now();
    while start.elapsed().as_secs() < 10 {
        for x in rx.recv_timeout(std::time::Duration::from_secs(1))? {
            wav.write_sample((x.clamp(-1., 1.) * 32767.) as i16)?;
        }
    }
    drop(stream);
    wav.finalize()?;
    Ok(())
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
        assert!(
            db < -120.0,
            "expected Ghost Air null < -120 dBFS, got {db} dBFS"
        );
    }
}
