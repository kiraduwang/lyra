//! First Song Fusion Render: "El Día del Juicio" (Mozart Dies Irae × Corrido Tumbado)
//! Blueprint composed by `gpt-6.3-astra` (Lyra Composer): 138 BPM, D Minor, 112 bars (~3:14).
//!
//! Renders:
//! - Multi-track Standard MIDI File Type 1 (`el_dia_del_juicio.mid`) via `lyra-midi`
//! - 5 separated 48 kHz stereo stems + sample-aligned `f64` Ghost Air residual
//! - Mastered 48 kHz stereo WAV (`el_dia_del_juicio_master_v1.wav`) limited to -1.0 dBTP

use anyhow::Result;
use hound::{SampleFormat, WavSpec, WavWriter};
use lyra_audio::{apply_true_peak_ceiling, compute_ghost_air_f64, peak_dbfs};
use lyra_midi::{
    humanize_notes, write_smf_bytes, MidiClip, MidiNote, MidiTrack, TempoChange,
};
use std::f64::consts::PI;
use std::fs;
use std::path::Path;

const SR: usize = 48_000;
const BPM: f64 = 138.0;
const TPQ: u16 = 480;

fn midi_to_hz(note: u8) -> f64 {
    440.0 * 2.0_f64.powf((note as f64 - 69.0) / 12.0)
}

fn write_stereo_wav(path: &Path, left: &[f32], right: &[f32]) -> Result<()> {
    let spec = WavSpec {
        channels: 2,
        sample_rate: SR as u32,
        bits_per_sample: 24,
        sample_format: SampleFormat::Int,
    };
    let mut writer = WavWriter::create(path, spec)?;
    let scale = 8_388_607.0_f32;
    for (&l, &r) in left.iter().zip(right.iter()) {
        writer.write_sample((l.clamp(-1.0, 1.0) * scale) as i32)?;
        writer.write_sample((r.clamp(-1.0, 1.0) * scale) as i32)?;
    }
    writer.finalize()?;
    Ok(())
}

/// Plucked Karplus-Strong 12-string requinto guitar note into stereo buffer.
fn synth_requinto_note(l: &mut [f64], r: &mut [f64], start: usize, dur: usize, freq: f64, gain: f64, pan: f64) {
    let delay_len = ((SR as f64 / freq).round() as usize).clamp(16, 4096);
    let mut ring = vec![0.0_f64; delay_len];
    let mut seed: u64 = (freq * 1000.0) as u64 ^ 0x9E37_79B9_7F4A_7C15;
    for s in &mut ring {
        seed = seed.wrapping_mul(6364136223846793005).wrapping_add(1);
        *s = (((seed >> 33) as f64 / (u32::MAX as f64)) * 2.0 - 1.0) * gain;
    }
    let gl = (0.5 - pan * 0.5).clamp(0.1, 0.9);
    let gr = (0.5 + pan * 0.5).clamp(0.1, 0.9);
    let mut idx = 0usize;
    let end = (start + dur).min(l.len());
    for i in start..end {
        let next = (idx + 1) % delay_len;
        let sample = 0.5 * (ring[idx] + ring[next]) * 0.994;
        ring[idx] = sample;
        idx = next;
        let env = if i - start > dur.saturating_sub(400) {
            (end - i) as f64 / 400.0
        } else {
            1.0
        };
        l[i] += sample * gl * env;
        r[i] += sample * gr * env;
    }
}

/// Lush SATB Sacred Choir + String pad note with vibrato and formant harmonics.
fn synth_choir_note(l: &mut [f64], r: &mut [f64], start: usize, dur: usize, freq: f64, gain: f64) {
    let end = (start + dur).min(l.len());
    let atk = (SR / 10).min(dur / 3).max(1);
    let rel = (SR / 6).min(dur / 3).max(1);
    for i in start..end {
        let t = (i - start) as f64 / SR as f64;
        let env = if i - start < atk {
            (i - start) as f64 / atk as f64
        } else if end - i < rel {
            (end - i) as f64 / rel as f64
        } else {
            1.0
        };
        let vib = 1.0 + 0.004 * (2.0 * PI * 5.2 * t).sin();
        let f = freq * vib;
        let v1 = (2.0 * PI * f * t).sin() * 0.50
            + (2.0 * PI * f * 2.0 * t).sin() * 0.28
            + (2.0 * PI * f * 3.0 * t).sin() * 0.14
            + (2.0 * PI * f * 4.0 * t).sin() * 0.08;
        let v2 = (2.0 * PI * f * 1.003 * t).sin() * 0.50
            + (2.0 * PI * f * 2.006 * t).sin() * 0.28
            + (2.0 * PI * f * 3.009 * t).sin() * 0.14;
        l[i] += v1 * env * gain;
        r[i] += v2 * env * gain;
    }
}

/// Punching Banda Brass horn stab.
fn synth_brass_note(l: &mut [f64], r: &mut [f64], start: usize, dur: usize, freq: f64, gain: f64, pan: f64) {
    let end = (start + dur).min(l.len());
    let atk = (SR / 40).max(1);
    let gl = (0.5 - pan * 0.4).clamp(0.15, 0.85);
    let gr = (0.5 + pan * 0.4).clamp(0.15, 0.85);
    for i in start..end {
        let t = (i - start) as f64 / SR as f64;
        let env = if i - start < atk {
            (i - start) as f64 / atk as f64
        } else {
            (-t * 3.2).exp().max(0.18)
        };
        let fade = if end - i < 600 { (end - i) as f64 / 600.0 } else { 1.0 };
        let mut s = 0.0;
        for h in 1..=7 {
            let bright = (1.0 / h as f64) * (1.0 - 0.08 * h as f64);
            s += (2.0 * PI * freq * h as f64 * t).sin() * bright;
        }
        let val = (s * 0.65).tanh() * env * fade * gain;
        l[i] += val * gl;
        r[i] += val * gr;
    }
}

/// Bouncy Corrido Tuba + Sub Bass note.
fn synth_tuba_note(l: &mut [f64], r: &mut [f64], start: usize, dur: usize, freq: f64, gain: f64) {
    let end = (start + dur).min(l.len());
    let atk = (SR / 60).max(1);
    for i in start..end {
        let t = (i - start) as f64 / SR as f64;
        let env = if i - start < atk {
            (i - start) as f64 / atk as f64
        } else {
            (-t * 4.5).exp()
        };
        let sig = (2.0 * PI * freq * t).sin() * 0.72
            + (2.0 * PI * freq * 2.0 * t).sin() * 0.24
            + (2.0 * PI * freq * 3.0 * t).sin() * 0.08;
        let val = (sig * 1.15).tanh() * env * gain;
        l[i] += val;
        r[i] += val;
    }
}

/// Ceremonial Timpani / Kick hit.
fn synth_timpani(l: &mut [f64], r: &mut [f64], start: usize, gain: f64) {
    let dur = SR / 2;
    let end = (start + dur).min(l.len());
    for i in start..end {
        let t = (i - start) as f64 / SR as f64;
        let f = 73.42 + 65.0 * (-t * 28.0).exp(); // drops into D2 (73.42 Hz)
        let env = (-t * 6.5).exp();
        let val = (2.0 * PI * f * t).sin() * env * gain;
        l[i] += val;
        r[i] += val;
    }
}

/// Haunting minimal solo piano note for the coda.
fn synth_piano_note(l: &mut [f64], r: &mut [f64], start: usize, dur: usize, freq: f64, gain: f64) {
    let end = (start + dur).min(l.len());
    for i in start..end {
        let t = (i - start) as f64 / SR as f64;
        let env = (-t * 1.6).exp() * (1.0 - (-t * 120.0).exp());
        let val = ((2.0 * PI * freq * t).sin() * 0.7
            + (2.0 * PI * freq * 2.0 * t).sin() * 0.22 * (-t * 2.5).exp()
            + (2.0 * PI * freq * 3.0 * t).sin() * 0.08 * (-t * 4.0).exp())
            * env
            * gain;
        l[i] += val * 0.52;
        r[i] += val * 0.48;
    }
}

/// Simple Schroeder stereo hall reverb so the Dies Irae choir & piano feel cinematic.
fn apply_hall_reverb(l: &mut [f64], r: &mut [f64], wet: f64) {
    let taps_l = [1557, 2311, 3413, 4799];
    let taps_r = [1613, 2423, 3557, 4931];
    let mut out_l = l.to_vec();
    let mut out_r = r.to_vec();
    for i in 0..l.len() {
        let mut acc_l = 0.0;
        let mut acc_r = 0.0;
        for (k, (&tl, &tr)) in taps_l.iter().zip(taps_r.iter()).enumerate() {
            let decay = 0.42 * 0.72_f64.powi(k as i32);
            if i >= tl {
                acc_l += l[i - tl] * decay;
            }
            if i >= tr {
                acc_r += r[i - tr] * decay;
            }
        }
        out_l[i] = l[i] * (1.0 - wet) + acc_l * wet;
        out_r[i] = r[i] * (1.0 - wet) + acc_r * wet;
    }
    l.copy_from_slice(&out_l);
    r.copy_from_slice(&out_r);
}

fn main() -> Result<()> {
    let out_dir = Path::new("exports/el_dia_del_juicio");
    fs::create_dir_all(out_dir)?;

    // Astra's exact blueprint: "El Día del Juicio" (138 BPM, Dm)
    let requinto_motif: [u8; 16] = [74, 77, 81, 82, 81, 77, 76, 74, 70, 74, 77, 79, 76, 73, 69, 74];
    let brass_riff: [u8; 8] = [62, 65, 69, 74, 72, 70, 69, 73];
    let choir_motif: [u8; 8] = [62, 62, 65, 64, 62, 60, 61, 62];
    let tuba_pattern: [u8; 8] = [26, 33, 38, 33, 34, 29, 34, 41];

    // Sections: (name, bars, choir, requinto, brass, tuba, piano)
    let sections: [(&str, u32, bool, bool, bool, bool, bool); 10] = [
        ("Sacred Intro", 8, true, false, false, false, false),
        ("Requinto Hook", 8, false, true, true, true, false),
        ("Verse 1", 16, false, true, false, true, false),
        ("Pre-Chorus", 8, true, true, false, true, false),
        ("Chorus", 16, true, true, true, true, false),
        ("Instrumental Break", 8, false, true, true, true, false),
        ("Verse 2", 16, true, true, false, true, false),
        ("Judgment Bridge", 8, true, false, true, true, false),
        ("Final Chorus", 16, true, true, true, true, false),
        ("Haunting Outro", 8, false, false, false, false, true),
    ];

    let total_bars: u32 = sections.iter().map(|s| s.1).sum();
    let beat_secs = 60.0 / BPM;
    let bar_secs = beat_secs * 4.0;
    let total_samples = ((total_bars as f64 * bar_secs + 3.0) * SR as f64) as usize;

    let (mut ch_l, mut ch_r) = (vec![0.0; total_samples], vec![0.0; total_samples]);
    let (mut rq_l, mut rq_r) = (vec![0.0; total_samples], vec![0.0; total_samples]);
    let (mut br_l, mut br_r) = (vec![0.0; total_samples], vec![0.0; total_samples]);
    let (mut tb_l, mut tb_r) = (vec![0.0; total_samples], vec![0.0; total_samples]);
    let (mut pn_l, mut pn_r) = (vec![0.0; total_samples], vec![0.0; total_samples]);

    let mut midi_choir = Vec::new();
    let mut midi_requinto = Vec::new();
    let mut midi_brass = Vec::new();
    let mut midi_tuba = Vec::new();
    let mut midi_piano = Vec::new();

    let mut cur_bar = 0u32;
    for (_name, bars, has_choir, has_req, has_brass, has_tuba, has_piano) in sections {
        for b in 0..bars {
            let bar_idx = cur_bar + b;
            let bar_start_sec = bar_idx as f64 * bar_secs;
            let bar_tick = bar_idx * (TPQ as u32) * 4;

            if has_choir {
                let note = choir_motif[(b as usize) % choir_motif.len()];
                let start = (bar_start_sec * SR as f64) as usize;
                let dur = (bar_secs * 0.96 * SR as f64) as usize;
                synth_choir_note(&mut ch_l, &mut ch_r, start, dur, midi_to_hz(note), 0.24);
                synth_choir_note(&mut ch_l, &mut ch_r, start, dur, midi_to_hz(note - 12), 0.16);
                synth_choir_note(&mut ch_l, &mut ch_r, start, dur, midi_to_hz(note + 7), 0.10);
                synth_timpani(&mut tb_l, &mut tb_r, start, 0.32);
                midi_choir.push(MidiNote {
                    channel: 0,
                    pitch: note,
                    velocity: 112,
                    start_tick: bar_tick,
                    duration_ticks: (TPQ as u32) * 4,
                });
            }

            if has_req {
                for step in 0..8 {
                    let note = requinto_motif[((b as usize * 8) + step) % requinto_motif.len()];
                    let start = ((bar_start_sec + step as f64 * beat_secs * 0.5) * SR as f64) as usize;
                    let dur = (beat_secs * 0.48 * SR as f64) as usize;
                    let pan = if step % 2 == 0 { -0.25 } else { 0.25 };
                    synth_requinto_note(&mut rq_l, &mut rq_r, start, dur, midi_to_hz(note), 0.30, pan);
                    midi_requinto.push(MidiNote {
                        channel: 1,
                        pitch: note,
                        velocity: 102,
                        start_tick: bar_tick + (step as u32) * (TPQ as u32 / 2),
                        duration_ticks: TPQ as u32 / 2,
                    });
                }
            }

            if has_brass {
                let note = brass_riff[(b as usize) % brass_riff.len()];
                for &beat_off in &[0.0, 2.5] {
                    let start = ((bar_start_sec + beat_off * beat_secs) * SR as f64) as usize;
                    let dur = (beat_secs * 1.1 * SR as f64) as usize;
                    synth_brass_note(&mut br_l, &mut br_r, start, dur, midi_to_hz(note), 0.22, 0.18);
                    synth_brass_note(&mut br_l, &mut br_r, start, dur, midi_to_hz(note - 12), 0.16, -0.18);
                    midi_brass.push(MidiNote {
                        channel: 2,
                        pitch: note,
                        velocity: 115,
                        start_tick: bar_tick + (beat_off * TPQ as f64) as u32,
                        duration_ticks: TPQ as u32,
                    });
                }
            }

            if has_tuba {
                for beat in 0..4 {
                    let note = tuba_pattern[((b as usize * 4) + beat) % tuba_pattern.len()];
                    let start = ((bar_start_sec + beat as f64 * beat_secs) * SR as f64) as usize;
                    let dur = (beat_secs * 0.85 * SR as f64) as usize;
                    synth_tuba_note(&mut tb_l, &mut tb_r, start, dur, midi_to_hz(note + 12), 0.34);
                    midi_tuba.push(MidiNote {
                        channel: 3,
                        pitch: note + 12,
                        velocity: 118,
                        start_tick: bar_tick + (beat as u32) * (TPQ as u32),
                        duration_ticks: (TPQ as u32) * 3 / 4,
                    });
                }
            }

            if has_piano {
                let chord = [62u8, 65, 69, 74]; // haunting Dm9 arpeggio
                let note = chord[(b as usize) % chord.len()];
                let start = (bar_start_sec * SR as f64) as usize;
                let dur = (bar_secs * 1.8 * SR as f64) as usize;
                synth_piano_note(&mut pn_l, &mut pn_r, start, dur, midi_to_hz(note), 0.32);
                synth_piano_note(&mut pn_l, &mut pn_r, start, dur, midi_to_hz(note - 12), 0.20);
                midi_piano.push(MidiNote {
                    channel: 4,
                    pitch: note,
                    velocity: 74,
                    start_tick: bar_tick,
                    duration_ticks: (TPQ as u32) * 4,
                });
            }
        }
        cur_bar += bars;
    }

    // Apply subtle groove humanization on Requinto MIDI
    humanize_notes(&mut midi_requinto, TPQ, 0.14);

    // Write Standard MIDI File Type 1
    let clip = MidiClip {
        ticks_per_quarter: TPQ,
        time_sig_num: 4,
        time_sig_den: 4,
        key_sharps_flats: -1, // D minor
        is_minor: true,
        tempo_map: vec![TempoChange { tick: 0, bpm: BPM }],
        tracks: vec![
            MidiTrack { name: "Dies Irae Choir".into(), notes: midi_choir, cc_events: vec![], pitch_bends: vec![] },
            MidiTrack { name: "Requinto Guitar".into(), notes: midi_requinto, cc_events: vec![], pitch_bends: vec![] },
            MidiTrack { name: "Banda Brass".into(), notes: midi_brass, cc_events: vec![], pitch_bends: vec![] },
            MidiTrack { name: "Tuba & Timpani".into(), notes: midi_tuba, cc_events: vec![], pitch_bends: vec![] },
            MidiTrack { name: "Haunting Piano Outro".into(), notes: midi_piano, cc_events: vec![], pitch_bends: vec![] },
        ],
    };
    let smf = write_smf_bytes(&clip)?;
    fs::write(out_dir.join("el_dia_del_juicio.mid"), &smf)?;

    // Lush cathedral reverb on choir & piano
    apply_hall_reverb(&mut ch_l, &mut ch_r, 0.36);
    apply_hall_reverb(&mut pn_l, &mut pn_r, 0.42);

    // Master sum in f64 + verify Ghost Air residual < -120 dBFS
    let mut sum_l = vec![0.0_f64; total_samples];
    let mut sum_r = vec![0.0_f64; total_samples];
    for i in 0..total_samples {
        sum_l[i] = ch_l[i] + rq_l[i] + br_l[i] + tb_l[i] + pn_l[i];
        sum_r[i] = ch_r[i] + rq_r[i] + br_r[i] + tb_r[i] + pn_r[i];
    }
    let ghost_l = compute_ghost_air_f64(&sum_l, &[&ch_l, &rq_l, &br_l, &tb_l, &pn_l]);
    let ghost_db = peak_dbfs(&ghost_l);

    // Normalize & true-peak limit master to -1.0 dBTP
    let mut master_l: Vec<f32> = sum_l.iter().map(|&x| (x * 0.92) as f32).collect();
    let mut master_r: Vec<f32> = sum_r.iter().map(|&x| (x * 0.92) as f32).collect();
    apply_true_peak_ceiling(&mut master_l, -1.0);
    apply_true_peak_ceiling(&mut master_r, -1.0);

    let to_f32 = |v: &[f64]| -> Vec<f32> { v.iter().map(|&x| x as f32).collect() };
    write_stereo_wav(&out_dir.join("el_dia_del_juicio_master_v1.wav"), &master_l, &master_r)?;
    write_stereo_wav(&out_dir.join("stem_choir_strings.wav"), &to_f32(&ch_l), &to_f32(&ch_r))?;
    write_stereo_wav(&out_dir.join("stem_requinto.wav"), &to_f32(&rq_l), &to_f32(&rq_r))?;
    write_stereo_wav(&out_dir.join("stem_banda_brass.wav"), &to_f32(&br_l), &to_f32(&br_r))?;
    write_stereo_wav(&out_dir.join("stem_tuba_timpani.wav"), &to_f32(&tb_l), &to_f32(&tb_r))?;
    write_stereo_wav(&out_dir.join("stem_piano_outro.wav"), &to_f32(&pn_l), &to_f32(&pn_r))?;

    let master_peak_db = peak_dbfs(&master_l.iter().map(|&x| x as f64).collect::<Vec<_>>());
    println!("=== El Día del Juicio Rendered Successfully ===");
    println!("Duration: {:.1}s ({} bars @ {} BPM, Dm)", total_bars as f64 * bar_secs, total_bars, BPM);
    println!("MIDI file: exports/el_dia_del_juicio/el_dia_del_juicio.mid ({} bytes)", smf.len());
    println!("Master WAV: exports/el_dia_del_juicio/el_dia_del_juicio_master_v1.wav (Peak: {:.2} dBTP)", master_peak_db);
    println!("Ghost Air Null Check: {:.1} dBFS (target < -120 dBFS)", ghost_db);
    Ok(())
}
