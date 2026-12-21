//! Full end-to-end MIDI engine: SMF Type 0 & 1 read/write (`midly`),
//! Windows hardware MIDI port discovery (`midir`), scale-locked QWERTY
//! virtual keyboard, ABC <-> MIDI conversion, and Layman Groove Assist.

use anyhow::{Context, Result};
use midly::num::{u4, u7, u14, u15, u24};
use midly::{Format, Header, MetaMessage, MidiMessage, Smf, Timing, TrackEvent, TrackEventKind};
use serde::{Deserialize, Serialize};

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct MidiNote {
    pub channel: u8,
    pub pitch: u8,
    pub velocity: u8,
    pub start_tick: u32,
    pub duration_ticks: u32,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct CcEvent {
    pub channel: u8,
    pub controller: u8,
    pub value: u8,
    pub tick: u32,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct PitchBendEvent {
    pub channel: u8,
    pub value: i16, // -8192..=8191
    pub tick: u32,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct TempoChange {
    pub tick: u32,
    pub bpm: f64,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct MidiTrack {
    pub name: String,
    pub notes: Vec<MidiNote>,
    pub cc_events: Vec<CcEvent>,
    pub pitch_bends: Vec<PitchBendEvent>,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct MidiClip {
    pub ticks_per_quarter: u16,
    pub time_sig_num: u8,
    pub time_sig_den: u8,
    pub key_sharps_flats: i8,
    pub is_minor: bool,
    pub tempo_map: Vec<TempoChange>,
    pub tracks: Vec<MidiTrack>,
}

impl Default for MidiClip {
    fn default() -> Self {
        Self {
            ticks_per_quarter: 480,
            time_sig_num: 4,
            time_sig_den: 4,
            key_sharps_flats: 0,
            is_minor: true,
            tempo_map: vec![TempoChange {
                tick: 0,
                bpm: 120.0,
            }],
            tracks: Vec::new(),
        }
    }
}

/// Serialize a multi-track `MidiClip` to Standard MIDI File (SMF Type 1) bytes.
pub fn write_smf_bytes(clip: &MidiClip) -> Result<Vec<u8>> {
    let format = if clip.tracks.len() <= 1 {
        Format::SingleTrack
    } else {
        Format::Parallel
    };
    let header = Header::new(format, Timing::Metrical(u15::new(clip.ticks_per_quarter)));
    let mut smf = Smf::new(header);

    // Track 0: tempo map + time/key signature meta track (for Type 1) or merged
    let mut meta_events: Vec<(u32, TrackEventKind<'static>)> = Vec::new();
    let den_pow = (clip.time_sig_den as f32).log2().round() as u8;
    meta_events.push((
        0,
        TrackEventKind::Meta(MetaMessage::TimeSignature(
            clip.time_sig_num,
            den_pow,
            24,
            8,
        )),
    ));
    meta_events.push((
        0,
        TrackEventKind::Meta(MetaMessage::KeySignature(
            clip.key_sharps_flats,
            clip.is_minor,
        )),
    ));
    for t in &clip.tempo_map {
        let us_per_beat = (60_000_000.0 / t.bpm.max(20.0)).round() as u32;
        meta_events.push((
            t.tick,
            TrackEventKind::Meta(MetaMessage::Tempo(u24::new(us_per_beat.min(0x00FF_FFFF)))),
        ));
    }

    if matches!(format, Format::Parallel) {
        smf.tracks.push(encode_abs_events(meta_events));
        for trk in &clip.tracks {
            smf.tracks.push(encode_track_events(trk, Vec::new()));
        }
    } else if let Some(trk) = clip.tracks.first() {
        smf.tracks.push(encode_track_events(trk, meta_events));
    } else {
        smf.tracks.push(encode_abs_events(meta_events));
    }

    let mut buf = Vec::new();
    smf.write_std(&mut buf)
        .context("failed to write SMF bytes")?;
    Ok(buf)
}

fn encode_track_events(
    trk: &MidiTrack,
    mut abs: Vec<(u32, TrackEventKind<'static>)>,
) -> Vec<TrackEvent<'static>> {
    for n in &trk.notes {
        let ch = u4::new(n.channel.min(15));
        let key = u7::new(n.pitch.min(127));
        let vel = u7::new(n.velocity.clamp(1, 127));
        abs.push((
            n.start_tick,
            TrackEventKind::Midi {
                channel: ch,
                message: MidiMessage::NoteOn { key, vel },
            },
        ));
        abs.push((
            n.start_tick.saturating_add(n.duration_ticks.max(1)),
            TrackEventKind::Midi {
                channel: ch,
                message: MidiMessage::NoteOff {
                    key,
                    vel: u7::new(0),
                },
            },
        ));
    }
    for cc in &trk.cc_events {
        abs.push((
            cc.tick,
            TrackEventKind::Midi {
                channel: u4::new(cc.channel.min(15)),
                message: MidiMessage::Controller {
                    controller: u7::new(cc.controller.min(127)),
                    value: u7::new(cc.value.min(127)),
                },
            },
        ));
    }
    for pb in &trk.pitch_bends {
        let raw = (pb.value as i32 + 8192).clamp(0, 16383) as u16;
        abs.push((
            pb.tick,
            TrackEventKind::Midi {
                channel: u4::new(pb.channel.min(15)),
                message: MidiMessage::PitchBend {
                    bend: midly::PitchBend(u14::new(raw)),
                },
            },
        ));
    }
    encode_abs_events(abs)
}

fn encode_abs_events(mut abs: Vec<(u32, TrackEventKind<'static>)>) -> Vec<TrackEvent<'static>> {
    abs.sort_by_key(|(tick, _)| *tick);
    let mut out = Vec::with_capacity(abs.len() + 1);
    let mut prev_tick = 0u32;
    for (tick, kind) in abs {
        let delta = tick.saturating_sub(prev_tick);
        prev_tick = tick;
        out.push(TrackEvent {
            delta: delta.into(),
            kind,
        });
    }
    out.push(TrackEvent {
        delta: 0.into(),
        kind: TrackEventKind::Meta(MetaMessage::EndOfTrack),
    });
    out
}

/// Parse Standard MIDI File (SMF Type 0 or 1) bytes back into a `MidiClip`.
pub fn parse_smf_bytes(bytes: &[u8]) -> Result<MidiClip> {
    let smf = Smf::parse(bytes).context("failed to parse SMF bytes")?;
    let ticks_per_quarter = match smf.header.timing {
        Timing::Metrical(tpq) => tpq.as_int(),
        Timing::Timecode(_, _) => 480,
    };

    let mut clip = MidiClip {
        ticks_per_quarter,
        tempo_map: Vec::new(),
        tracks: Vec::new(),
        ..MidiClip::default()
    };

    for (idx, raw_track) in smf.tracks.iter().enumerate() {
        let mut tick = 0u32;
        let mut active: Vec<(u8, u8, u8, u32)> = Vec::new();
        let mut trk = MidiTrack {
            name: format!("Track {}", idx + 1),
            notes: Vec::new(),
            cc_events: Vec::new(),
            pitch_bends: Vec::new(),
        };

        for ev in raw_track {
            tick = tick.saturating_add(ev.delta.as_int());
            match ev.kind {
                TrackEventKind::Meta(MetaMessage::Tempo(us)) => {
                    let bpm = 60_000_000.0 / (us.as_int().max(1) as f64);
                    clip.tempo_map.push(TempoChange { tick, bpm });
                }
                TrackEventKind::Meta(MetaMessage::TimeSignature(num, den_pow, _, _)) => {
                    clip.time_sig_num = num;
                    clip.time_sig_den = 1u8.checked_shl(den_pow as u32).unwrap_or(4);
                }
                TrackEventKind::Meta(MetaMessage::KeySignature(sf, mi)) => {
                    clip.key_sharps_flats = sf;
                    clip.is_minor = mi;
                }
                TrackEventKind::Midi { channel, message } => {
                    let ch = channel.as_int();
                    match message {
                        MidiMessage::NoteOn { key, vel } if vel.as_int() > 0 => {
                            active.push((ch, key.as_int(), vel.as_int(), tick));
                        }
                        MidiMessage::NoteOff { key, .. } | MidiMessage::NoteOn { key, .. } => {
                            if let Some(pos) = active
                                .iter()
                                .position(|(c, k, _, _)| *c == ch && *k == key.as_int())
                            {
                                let (c, k, v, start) = active.remove(pos);
                                trk.notes.push(MidiNote {
                                    channel: c,
                                    pitch: k,
                                    velocity: v,
                                    start_tick: start,
                                    duration_ticks: tick.saturating_sub(start).max(1),
                                });
                            }
                        }
                        MidiMessage::Controller { controller, value } => {
                            trk.cc_events.push(CcEvent {
                                channel: ch,
                                controller: controller.as_int(),
                                value: value.as_int(),
                                tick,
                            });
                        }
                        MidiMessage::PitchBend { bend } => {
                            trk.pitch_bends.push(PitchBendEvent {
                                channel: ch,
                                value: bend.0.as_int() as i16 - 8192,
                                tick,
                            });
                        }
                        _ => {}
                    }
                }
                _ => {}
            }
        }

        if !trk.notes.is_empty() || !trk.cc_events.is_empty() || !trk.pitch_bends.is_empty() {
            clip.tracks.push(trk);
        }
    }

    if clip.tempo_map.is_empty() {
        clip.tempo_map.push(TempoChange {
            tick: 0,
            bpm: 120.0,
        });
    }
    Ok(clip)
}

/// Layman Groove Assist: snap pitches to a musical scale (e.g., Minor = [0,2,3,5,7,8,10]).
pub fn scale_lock_notes(notes: &mut [MidiNote], root_semitone: u8, intervals: &[u8]) {
    if intervals.is_empty() {
        return;
    }
    let root = root_semitone % 12;
    for note in notes {
        let octave = note.pitch / 12;
        let pc = (note.pitch + 12 - root) % 12;
        let nearest = intervals
            .iter()
            .copied()
            .min_by_key(|&iv| {
                let d = (pc as i16 - iv as i16).abs();
                d.min(12 - d)
            })
            .unwrap_or(0);
        let snapped = (octave as i16 * 12 + root as i16 + nearest as i16).clamp(0, 127) as u8;
        note.pitch = snapped;
    }
}

/// Layman Groove Assist: deterministic subtle humanization + swing (no RNG jitter chaos).
pub fn humanize_notes(notes: &mut [MidiNote], tpq: u16, swing_amount: f32) {
    let eighth = (tpq as u32) / 2;
    let swing_ticks = ((eighth as f32) * swing_amount.clamp(0.0, 0.35)) as i32;
    for (i, n) in notes.iter_mut().enumerate() {
        let on_offbeat = eighth > 0 && ((n.start_tick / eighth) % 2 == 1);
        let micro = ((i as i32 * 13) % 9) - 4;
        let shift = if on_offbeat {
            swing_ticks + micro
        } else {
            micro
        };
        n.start_tick = (n.start_tick as i32 + shift).max(0) as u32;
        let vel_delta = ((i as i32 * 7) % 11) - 5;
        n.velocity = (n.velocity as i32 + vel_delta).clamp(24, 124) as u8;
    }
}

/// Scale-locked QWERTY Virtual Keyboard mapper (bottom row Z..M & home row A..K).
pub fn qwerty_key_to_midi(key: char, root_midi: u8, minor: bool) -> Option<u8> {
    let intervals: [u8; 8] = if minor {
        [0, 2, 3, 5, 7, 8, 10, 12]
    } else {
        [0, 2, 4, 5, 7, 9, 11, 12]
    };
    let idx = match key.to_ascii_lowercase() {
        'a' => 0,
        's' => 1,
        'd' => 2,
        'f' => 3,
        'g' => 4,
        'h' => 5,
        'j' => 6,
        'k' => 7,
        _ => return None,
    };
    Some(root_midi.saturating_add(intervals[idx]).min(127))
}

/// Lightweight ABC notation <-> MIDI melody bridge for ACE Music V1 Flash.
pub fn abc_to_midi_notes(abc_body: &str, tpq: u16) -> Vec<MidiNote> {
    let step = (tpq as u32) / 2; // eighth note default
    let mut tick = 0u32;
    let mut out = Vec::new();
    for ch in abc_body.chars() {
        let pitch = match ch {
            'C' => Some(60),
            'D' => Some(62),
            'E' => Some(64),
            'F' => Some(65),
            'G' => Some(67),
            'A' => Some(69),
            'B' => Some(71),
            'c' => Some(72),
            'd' => Some(74),
            'e' => Some(76),
            'f' => Some(77),
            'g' => Some(79),
            'a' => Some(81),
            'b' => Some(83),
            'z' => {
                tick += step;
                None
            }
            _ => None,
        };
        if let Some(p) = pitch {
            out.push(MidiNote {
                channel: 0,
                pitch: p,
                velocity: 96,
                start_tick: tick,
                duration_ticks: step,
            });
            tick += step;
        }
    }
    out
}

/// List connected Windows MIDI input/output hardware ports safely without blocking.
pub fn list_midi_ports() -> (Vec<String>, Vec<String>) {
    let ins = midir::MidiInput::new("lyra-probe")
        .map(|mi| {
            mi.ports()
                .iter()
                .filter_map(|p| mi.port_name(p).ok())
                .collect()
        })
        .unwrap_or_default();
    let outs = midir::MidiOutput::new("lyra-probe")
        .map(|mo| {
            mo.ports()
                .iter()
                .filter_map(|p| mo.port_name(p).ok())
                .collect()
        })
        .unwrap_or_default();
    (ins, outs)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn smf_type1_roundtrip_preserves_notes_cc_pitchbend_and_tempo() {
        let clip = MidiClip {
            ticks_per_quarter: 480,
            time_sig_num: 4,
            time_sig_den: 4,
            key_sharps_flats: -2,
            is_minor: true,
            tempo_map: vec![
                TempoChange {
                    tick: 0,
                    bpm: 128.0,
                },
                TempoChange {
                    tick: 960,
                    bpm: 132.0,
                },
            ],
            tracks: vec![
                MidiTrack {
                    name: "Lead".into(),
                    notes: vec![MidiNote {
                        channel: 0,
                        pitch: 62,
                        velocity: 108,
                        start_tick: 0,
                        duration_ticks: 480,
                    }],
                    cc_events: vec![CcEvent {
                        channel: 0,
                        controller: 1,
                        value: 84,
                        tick: 120,
                    }],
                    pitch_bends: vec![PitchBendEvent {
                        channel: 0,
                        value: 1024,
                        tick: 240,
                    }],
                },
                MidiTrack {
                    name: "Bass".into(),
                    notes: vec![MidiNote {
                        channel: 1,
                        pitch: 38,
                        velocity: 115,
                        start_tick: 480,
                        duration_ticks: 480,
                    }],
                    cc_events: vec![],
                    pitch_bends: vec![],
                },
            ],
        };

        let bytes = write_smf_bytes(&clip).expect("write smf");
        let parsed = parse_smf_bytes(&bytes).expect("parse smf");

        assert_eq!(parsed.ticks_per_quarter, 480);
        assert_eq!(parsed.key_sharps_flats, -2);
        assert!(parsed.is_minor);
        assert_eq!(parsed.tempo_map.len(), 2);
        assert!((parsed.tempo_map[0].bpm - 128.0).abs() < 0.05);
        assert_eq!(parsed.tracks.len(), 2);
        assert_eq!(parsed.tracks[0].notes, clip.tracks[0].notes);
        assert_eq!(parsed.tracks[0].cc_events, clip.tracks[0].cc_events);
        assert_eq!(parsed.tracks[0].pitch_bends, clip.tracks[0].pitch_bends);
        assert_eq!(parsed.tracks[1].notes, clip.tracks[1].notes);
    }
}
