//! Permanent Score-First -> Real REAPER VST3 + Natural Intact Stem Phrases pipeline.
//!
//! Enforces Lyra's permanent three-stage law at the type and validation layer:
//! 1. Compose a real musical score (`ScoreProject` -> MIDI notes, voicings, sections).
//! 2. Perform MIDI tracks strictly via real REAPER VST3 plugins (`Vital.vst3` with
//!    verified binary state chunks) alongside intact natural stem phrases (>= 0.5s,
//!    <= +/- 2 semitones — permanently blocking grain-chopped resampling slop).
//! 3. Render via REAPER and verify EBU R128 mastering metrics third.

use anyhow::{Result, bail, ensure};
use serde::{Deserialize, Serialize};
use std::collections::BTreeMap;

pub const VITAL_VST3_LINE: &str = r#"<VST "VST3i: Vital (Vital Audio)" Vital.vst3 0 "" 1854596000{56535456697461766974616C00000000} """#;
pub const SFIZZ_VST3_LINE: &str = r#"<VST "VST3i: sfizz (SFZTools)" sfizz.vst3 0 "" 1110523426{E8FAB71815ED46E38B5983101E12993F} """#;

const SFIZZ_STATE_SUFFIX: [u8; 77] = [
    0x00, 0x00, 0x00, 0x00, 0x40, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x20, 0x00, 0x00,
    0x01, 0x00, 0x00, 0x00, 0x00, 0x3c, 0x00, 0x00, 0x00, 0x00, 0x00, 0xdc, 0x43, 0x00, 0x00, 0x00,
    0x00, 0x02, 0x00, 0x00, 0x00, 0x01, 0x00, 0x00, 0x00, 0x0a, 0x00, 0x00, 0x00, 0x03, 0x00, 0x00,
    0x00, 0x00, 0x00, 0xff, 0xff, 0xff, 0xff, 0x03, 0x00, 0x00, 0x00, 0x07, 0x00, 0x26, 0x93, 0x49,
    0x3f, 0x0a, 0x00, 0x00, 0x00, 0x00, 0x3f, 0x0b, 0x00, 0x00, 0x00, 0x80, 0x3f,
];

/// Maximum allowed pitch shift (in semitones) on natural isolated stem phrases
/// to preserve authentic acoustic timbre and prevent varispeed distortion.
pub const MAX_STEM_PITCH_SHIFT_SEMITONES: f32 = 2.0;

/// Minimum allowed stem phrase duration (in seconds) to permanently block
/// `flip.py`-style 0.17s note-by-note grain resampling slop.
pub const MIN_STEM_PHRASE_SECS: f64 = 0.5;

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum VitalPresetKind {
    SfzPiano,
    SfzStrings,
    SfzViola,
    SfzCello,
    SfzCelloSpic,
    SfzViolinSpic,
    SfzContrabass,
    SfzBrass,
    SfzTrombone,
    SfzTrumpet,
    SfzTuba,
    SfzTimpani,
    SfzHarp,
    SfzOrgan,
    SfzBass,
    SfzDrums,
    SfzDrumsFull,
    KeysRhodes,
    LeadPluck,
    SubBass,
    CathedralPad,
    DrumKick,
    DrumSnare,
    DrumHat,
}

impl VitalPresetKind {
    pub fn is_sfz(self) -> bool {
        !matches!(
            self,
            Self::KeysRhodes
                | Self::LeadPluck
                | Self::SubBass
                | Self::CathedralPad
                | Self::DrumKick
                | Self::DrumSnare
                | Self::DrumHat
        )
    }
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct ScoreSection {
    pub name: String,
    pub start_bar: f64,
    pub end_bar: f64,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct ScoreNote {
    /// Start position in 16th-note steps from the start of the song (bar * 16 + step).
    pub step: f64,
    /// MIDI note number (0..=127).
    pub pitch: u8,
    /// Duration in 16th-note steps (> 0).
    pub duration_steps: f64,
    /// MIDI velocity (1..=127).
    pub velocity: u8,
}

fn default_fade_in() -> f64 {
    0.015
}

fn default_fade_out() -> f64 {
    0.08
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct MidiInstrumentTrack {
    pub name: String,
    pub preset: VitalPresetKind,
    #[serde(default)]
    pub sfz_path: Option<String>,
    #[serde(default)]
    pub gain_db: f32,
    /// Stereo pan in -1.0 (left) ..= 1.0 (right).
    #[serde(default)]
    pub pan: f32,
    pub notes: Vec<ScoreNote>,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct StemPlacement {
    pub at_bar: f64,
    pub source_start_secs: f64,
    pub duration_secs: f64,
    #[serde(default)]
    pub pitch_semitones: f32,
    #[serde(default)]
    pub gain_db: f32,
    #[serde(default = "default_fade_in")]
    pub fade_in_secs: f64,
    #[serde(default = "default_fade_out")]
    pub fade_out_secs: f64,
    #[serde(default)]
    pub reverse: bool,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct StemPhraseTrack {
    pub name: String,
    /// Relative or session-local WAV path (never committed as a hardcoded user path).
    pub source_wav: String,
    #[serde(default)]
    pub gain_db: f32,
    #[serde(default)]
    pub pan: f32,
    pub placements: Vec<StemPlacement>,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct ScoreProject {
    pub title: String,
    pub bpm: f64,
    pub bars: u32,
    pub key: String,
    #[serde(default)]
    pub sketch_mode: bool,
    #[serde(default)]
    pub reference_anchor: Option<String>,
    #[serde(default)]
    pub sections: Vec<ScoreSection>,
    #[serde(default)]
    pub midi_tracks: Vec<MidiInstrumentTrack>,
    #[serde(default)]
    pub stem_tracks: Vec<StemPhraseTrack>,
}

/// Validate musical bounds and permanently block grain-chopped stem resampling slop.
pub fn validate_score_project(project: &ScoreProject) -> Result<()> {
    ensure!(
        !project.title.trim().is_empty(),
        "score title cannot be empty"
    );
    ensure!(
        (40.0..=220.0).contains(&project.bpm),
        "BPM {} out of valid musical range 40..=220",
        project.bpm
    );
    ensure!(
        (4..=256).contains(&project.bars),
        "bar count {} out of valid range 4..=256",
        project.bars
    );
    ensure!(
        !project.midi_tracks.is_empty() || !project.stem_tracks.is_empty(),
        "score must contain at least one MIDI VST3 track or intact stem track"
    );

    for trk in &project.midi_tracks {
        ensure!(
            !trk.name.trim().is_empty(),
            "MIDI track name cannot be empty"
        );
        ensure!(
            (-60.0..=12.0).contains(&trk.gain_db),
            "MIDI track {} gain_db {} out of range",
            trk.name,
            trk.gain_db
        );
        ensure!(
            (-1.0..=1.0).contains(&trk.pan),
            "MIDI track {} pan {} out of range",
            trk.name,
            trk.pan
        );
        for n in &trk.notes {
            ensure!(n.pitch <= 127, "invalid MIDI pitch {}", n.pitch);
            ensure!(
                (1..=127).contains(&n.velocity),
                "invalid MIDI velocity {}",
                n.velocity
            );
            ensure!(
                n.step >= 0.0 && n.duration_steps > 0.0,
                "invalid MIDI note timing step={} dur={}",
                n.step,
                n.duration_steps
            );
        }
    }

    for trk in &project.stem_tracks {
        ensure!(
            !trk.name.trim().is_empty(),
            "stem track name cannot be empty"
        );
        for p in &trk.placements {
            ensure!(
                p.at_bar >= 0.0 && p.source_start_secs >= 0.0,
                "negative stem placement timing in {}",
                trk.name
            );
            if p.duration_secs < MIN_STEM_PHRASE_SECS {
                bail!(
                    "rejected stem placement in {}: duration {:.3}s < {:.2}s minimum (grain-chopping is permanently banned)",
                    trk.name,
                    p.duration_secs,
                    MIN_STEM_PHRASE_SECS
                );
            }
            if p.pitch_semitones.abs() > MAX_STEM_PITCH_SHIFT_SEMITONES {
                bail!(
                    "rejected stem placement in {}: pitch shift {:.2}st exceeds +/-{:.1}st natural-timbre limit",
                    trk.name,
                    p.pitch_semitones,
                    MAX_STEM_PITCH_SHIFT_SEMITONES
                );
            }
        }
    }

    Ok(())
}

/// Zero-dependency RFC 4648 base64 encoder wrapped to 128-char REAPER chunk lines.
fn b64_encode(input: &[u8]) -> String {
    const TABLE: &[u8; 64] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    let mut out = String::with_capacity(input.len().div_ceil(3) * 4);
    for chunk in input.chunks(3) {
        let b0 = chunk[0] as u32;
        let b1 = if chunk.len() > 1 { chunk[1] as u32 } else { 0 };
        let b2 = if chunk.len() > 2 { chunk[2] as u32 } else { 0 };
        let triple = (b0 << 16) | (b1 << 8) | b2;
        out.push(TABLE[((triple >> 18) & 0x3F) as usize] as char);
        out.push(TABLE[((triple >> 12) & 0x3F) as usize] as char);
        if chunk.len() > 1 {
            out.push(TABLE[((triple >> 6) & 0x3F) as usize] as char);
        } else {
            out.push('=');
        }
        if chunk.len() > 2 {
            out.push(TABLE[(triple & 0x3F) as usize] as char);
        } else {
            out.push('=');
        }
    }
    out
}

/// Encode raw `.vital` UTF-8 JSON bytes into a REAPER-verified `<VST "VST3i: Vital (Vital Audio)" ...>` block.
pub fn encode_vital_vst3_block(vital_json: &[u8]) -> Result<String> {
    ensure!(
        vital_json.starts_with(b"{") && vital_json.ends_with(b"}"),
        "Vital preset payload must be a JSON object"
    );

    // Verified REAPER 7.86 + JUCE VST3 Vital 1.6.x binary framing:
    // payload = json + 17 zero bytes + "JUCEPrivateData"
    let payload_len = (vital_json.len() + 32) as u32;
    let ccnk_size = 152u32 + payload_len;
    let component_len = 16u32 + 8u32 + ccnk_size;
    let blob_len = 4u32 + 4u32 + component_len + 8u32;

    // 44-byte REAPER VST3 header line (h0)
    let mut h0 = Vec::with_capacity(44);
    h0.extend_from_slice(&[
        0xA0, 0xE3, 0x8A, 0x6E, 0xEE, 0x5E, 0xED, 0xFE, 0x00, 0x00, 0x00, 0x00, 0x02, 0x00, 0x00,
        0x00, 0x01, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x02, 0x00, 0x00, 0x00, 0x00, 0x00,
        0x00, 0x00,
    ]);
    h0.extend_from_slice(&blob_len.to_le_bytes());
    h0.extend_from_slice(&[0x01, 0x00, 0x00, 0x00, 0xFF, 0xFF, 0x00, 0x00]);

    // Main VST3 component + controller state blob
    let mut blob = Vec::with_capacity(blob_len as usize);
    blob.extend_from_slice(&component_len.to_le_bytes());
    blob.extend_from_slice(&1u32.to_le_bytes());
    blob.extend_from_slice(b"VstW");
    blob.extend_from_slice(&[0, 0, 0, 8, 0, 0, 0, 1, 0, 0, 0, 0]);
    blob.extend_from_slice(b"CcnK");
    blob.extend_from_slice(&ccnk_size.to_be_bytes());
    blob.extend_from_slice(b"FBCh");
    blob.extend_from_slice(&2u32.to_be_bytes());
    blob.extend_from_slice(b"Vita");
    blob.extend_from_slice(&[0x00, 0x01, 0x06, 0x04]);
    blob.extend_from_slice(&[0u8; 132]);
    blob.extend_from_slice(&payload_len.to_be_bytes());
    blob.extend_from_slice(vital_json);
    blob.extend_from_slice(&[0u8; 17]);
    blob.extend_from_slice(b"JUCEPrivateData");
    blob.extend_from_slice(&[0u8; 8]);
    debug_assert_eq!(blob.len(), blob_len as usize);

    let mut out = String::new();
    out.push_str("      ");
    out.push_str(VITAL_VST3_LINE);
    out.push('\n');
    out.push_str("        ");
    out.push_str(&b64_encode(&h0));
    out.push('\n');

    let b64_blob = b64_encode(&blob);
    for chunk in b64_blob.as_bytes().chunks(256) {
        out.push_str("        ");
        out.push_str(std::str::from_utf8(chunk)?);
        out.push('\n');
    }
    out.push_str("        AAAAAAAA\n");
    out.push_str("      >\n");
    Ok(out)
}

/// Encode an `.sfz` path into a REAPER-verified `<VST "VST3i: sfizz (SFZTools)" ...>` block.
pub fn encode_sfizz_vst3_block(sfz_path: &str) -> Result<String> {
    ensure!(
        !sfz_path.trim().is_empty() && sfz_path.ends_with(".sfz"),
        "invalid SFZ path: {sfz_path}"
    );
    let mut path_bytes = sfz_path.replace('\\', "/").into_bytes();
    path_bytes.push(0);

    let mut state = Vec::with_capacity(12 + path_bytes.len() + SFIZZ_STATE_SUFFIX.len());
    state.extend_from_slice(&5u64.to_le_bytes());
    state.extend_from_slice(&(path_bytes.len() as u32).to_le_bytes());
    state.extend_from_slice(&path_bytes);
    state.extend_from_slice(&SFIZZ_STATE_SUFFIX);

    let mut blob = Vec::with_capacity(8 + state.len() + 8);
    blob.extend_from_slice(&(state.len() as u32).to_le_bytes());
    blob.extend_from_slice(&1u32.to_le_bytes());
    blob.extend_from_slice(&state);
    blob.extend_from_slice(&[0u8; 8]);

    let mut h0 = Vec::with_capacity(44);
    h0.extend_from_slice(&[
        0x22, 0x3E, 0x31, 0x42, 0xEE, 0x5E, 0xED, 0xFE, 0x00, 0x00, 0x00, 0x00, 0x02, 0x00, 0x00,
        0x00, 0x01, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x02, 0x00, 0x00, 0x00, 0x00, 0x00,
        0x00, 0x00,
    ]);
    h0.extend_from_slice(&(blob.len() as u32).to_le_bytes());
    h0.extend_from_slice(&[0x01, 0x00, 0x00, 0x00, 0xFF, 0xFF, 0x00, 0x00]);

    let mut out = String::new();
    out.push_str("      ");
    out.push_str(SFIZZ_VST3_LINE);
    out.push('\n');
    out.push_str("        ");
    out.push_str(&b64_encode(&h0));
    out.push('\n');

    let b64_blob = b64_encode(&blob);
    for chunk in b64_blob.as_bytes().chunks(256) {
        out.push_str("        ");
        out.push_str(std::str::from_utf8(chunk)?);
        out.push('\n');
    }
    out.push_str("        AAAAAAAA\n");
    out.push_str("      >\n");
    Ok(out)
}

fn sanitize_rpp_label(s: &str) -> String {
    s.chars()
        .map(|c| {
            if c.is_ascii_alphanumeric() || matches!(c, ' ' | '_' | '-' | '.') {
                c
            } else {
                '_'
            }
        })
        .take(60)
        .collect()
}

/// Build a REAPER `.rpp` project combining real `Vital.vst3` MIDI tracks and intact stem tracks.
pub fn build_reaper_rpp(
    project: &ScoreProject,
    vital_json_by_track: &BTreeMap<String, Vec<u8>>,
    render_file: &str,
) -> Result<String> {
    validate_score_project(project)?;
    let bar_secs = 240.0 / project.bpm;
    let total_secs = project.bars as f64 * bar_secs + 1.5;

    let mut rpp = String::new();
    rpp.push_str("<REAPER_PROJECT 0.1 \"7.86/win64\" 0\n");
    rpp.push_str(&format!("  TEMPO {:.4} 4 4\n", project.bpm));
    rpp.push_str("  SAMPLERATE 48000 1 0\n");
    rpp.push_str(&format!("  RENDER_FILE \"{}\"\n", render_file));
    rpp.push_str("  RENDER_PATTERN \"\"\n");
    rpp.push_str("  RENDER_FMT 0 2 48000\n");
    rpp.push_str(&format!("  RENDER_RANGE 0 0 {:.4} 18 1000\n", total_secs));
    rpp.push_str("  <RENDER_CFG\n    ZXZhdxgAAA==\n  >\n");

    for (idx, sec) in project.sections.iter().enumerate() {
        rpp.push_str(&format!(
            "  MARKER {} {:.4} \"{}\" 0 0 1 B\n",
            idx + 1,
            sec.start_bar * bar_secs,
            sanitize_rpp_label(&sec.name)
        ));
    }

    // Real sfizz.vst3 / Vital.vst3 MIDI tracks
    for trk in &project.midi_tracks {
        let gain_lin = 10f32.powf(trk.gain_db / 20.0);
        let vst_block = if trk.preset.is_sfz() || trk.sfz_path.is_some() {
            let sfz_path = trk
                .sfz_path
                .as_deref()
                .ok_or_else(|| anyhow::anyhow!("missing sfz_path for track {}", trk.name))?;
            encode_sfizz_vst3_block(sfz_path)?
        } else {
            let vital_json = vital_json_by_track.get(&trk.name).ok_or_else(|| {
                anyhow::anyhow!("missing Vital JSON preset for track {}", trk.name)
            })?;
            encode_vital_vst3_block(vital_json)?
        };

        rpp.push_str("  <TRACK\n");
        rpp.push_str(&format!("    NAME \"{}\"\n", sanitize_rpp_label(&trk.name)));
        rpp.push_str(&format!(
            "    VOLPAN {:.5} {:.4} -1 -1 1\n",
            gain_lin, trk.pan
        ));
        rpp.push_str(
            "    <FXCHAIN\n      SHOW 0\n      LASTSEL 0\n      DOCKED 0\n      BYPASS 0 0 0\n",
        );
        rpp.push_str(&vst_block);
        rpp.push_str("    >\n");

        // Convert 16th-note ScoreNotes to REAPER 960 PPQ delta MIDI events
        let mut events: Vec<(u64, u8, u8, u8)> = Vec::with_capacity(trk.notes.len() * 2);
        for n in &trk.notes {
            let start_tick = (n.step * 240.0).round() as u64;
            let end_tick = ((n.step + n.duration_steps) * 240.0)
                .round()
                .max((start_tick + 20) as f64) as u64;
            events.push((start_tick, 0x90, n.pitch, n.velocity));
            events.push((end_tick, 0x80, n.pitch, 0));
        }
        events.sort_by_key(|e| (e.0, if e.1 == 0x80 { 0u8 } else { 1u8 }, e.2));

        rpp.push_str("    <ITEM\n");
        rpp.push_str("      POSITION 0\n");
        rpp.push_str(&format!("      LENGTH {:.4}\n", total_secs));
        rpp.push_str("      <SOURCE MIDI\n        HASDATA 1 960 QN\n");
        let mut prev_tick = 0u64;
        for (tick, status, d1, d2) in events {
            let delta = tick.saturating_sub(prev_tick);
            prev_tick = tick;
            rpp.push_str(&format!(
                "        E {delta} {status:02x} {d1:02x} {d2:02x}\n"
            ));
        }
        let end_tick = ((project.bars as u64) * 4 * 960).saturating_sub(prev_tick);
        rpp.push_str(&format!("        E {end_tick} b0 7b 00\n"));
        rpp.push_str("      >\n    >\n  >\n");
    }

    // Natural intact stem phrase tracks
    for trk in &project.stem_tracks {
        let gain_lin = 10f32.powf(trk.gain_db / 20.0);
        rpp.push_str("  <TRACK\n");
        rpp.push_str(&format!("    NAME \"{}\"\n", sanitize_rpp_label(&trk.name)));
        rpp.push_str(&format!(
            "    VOLPAN {:.5} {:.4} -1 -1 1\n",
            gain_lin, trk.pan
        ));
        for p in &trk.placements {
            let item_gain = 10f32.powf(p.gain_db / 20.0);
            rpp.push_str("    <ITEM\n");
            rpp.push_str(&format!("      POSITION {:.5}\n", p.at_bar * bar_secs));
            rpp.push_str(&format!("      LENGTH {:.5}\n", p.duration_secs));
            rpp.push_str(&format!("      SOFFS {:.5}\n", p.source_start_secs));
            rpp.push_str(&format!("      VOLPAN {:.5} 0 1 -1\n", item_gain));
            rpp.push_str(&format!("      FADEIN 1 {:.4} 0 1 0 0 0\n", p.fade_in_secs));
            rpp.push_str(&format!(
                "      FADEOUT 1 {:.4} 0 1 0 0 0\n",
                p.fade_out_secs
            ));
            if p.pitch_semitones.abs() > 1e-4 {
                rpp.push_str(&format!(
                    "      PLAYRATE 1 1 {:.4} -1 0 0.0025\n",
                    p.pitch_semitones
                ));
            }
            rpp.push_str("      <SOURCE WAVE\n");
            rpp.push_str(&format!("        FILE \"{}\"\n", trk.source_wav));
            rpp.push_str("      >\n    >\n");
        }
        rpp.push_str("  >\n");
    }

    rpp.push_str(">\n");
    Ok(rpp)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn rejects_grain_chopped_and_overpitched_stem_slop() {
        let bad_short = ScoreProject {
            title: "Bad".into(),
            bpm: 138.0,
            bars: 16,
            key: "Dm".into(),
            sketch_mode: true,
            reference_anchor: None,
            sections: vec![],
            midi_tracks: vec![],
            stem_tracks: vec![StemPhraseTrack {
                name: "Choir".into(),
                source_wav: "choir.wav".into(),
                gain_db: 0.0,
                pan: 0.0,
                placements: vec![StemPlacement {
                    at_bar: 0.0,
                    source_start_secs: 1.0,
                    duration_secs: 0.17,
                    pitch_semitones: 0.0,
                    gain_db: 0.0,
                    fade_in_secs: 0.01,
                    fade_out_secs: 0.05,
                    reverse: false,
                }],
            }],
        };
        assert!(validate_score_project(&bad_short).is_err());

        let mut bad_pitch = bad_short;
        bad_pitch.stem_tracks[0].placements[0].duration_secs = 2.0;
        bad_pitch.stem_tracks[0].placements[0].pitch_semitones = 7.0;
        assert!(validate_score_project(&bad_pitch).is_err());
    }

    #[test]
    fn encodes_vital_vst3_block_and_builds_valid_rpp() {
        let minimal_json = br#"{"preset_name":"Test","settings":{"osc_1_on":1.0}}"#;
        let block = encode_vital_vst3_block(minimal_json).unwrap();
        assert!(block.contains(VITAL_VST3_LINE));
        assert!(block.contains("AAAAAAAA"));

        let project = ScoreProject {
            title: "Nocturne Sketch".into(),
            bpm: 140.0,
            bars: 16,
            key: "Dm".into(),
            sketch_mode: true,
            reference_anchor: Some("louis_guiabern".into()),
            sections: vec![ScoreSection {
                name: "Chorus".into(),
                start_bar: 8.0,
                end_bar: 16.0,
            }],
            midi_tracks: vec![
                MidiInstrumentTrack {
                    name: "Keys".into(),
                    preset: VitalPresetKind::KeysRhodes,
                    sfz_path: None,
                    gain_db: -4.0,
                    pan: -0.15,
                    notes: vec![ScoreNote {
                        step: 0.0,
                        pitch: 62,
                        duration_steps: 4.0,
                        velocity: 96,
                    }],
                },
                MidiInstrumentTrack {
                    name: "Grand Piano".into(),
                    preset: VitalPresetKind::SfzPiano,
                    sfz_path: Some("SalamanderGrandPiano/Salamander Grand Piano V3.sfz".into()),
                    gain_db: -2.0,
                    pan: 0.0,
                    notes: vec![ScoreNote {
                        step: 0.0,
                        pitch: 62,
                        duration_steps: 8.0,
                        velocity: 92,
                    }],
                },
            ],
            stem_tracks: vec![StemPhraseTrack {
                name: "Choir".into(),
                source_wav: "choir.wav".into(),
                gain_db: -3.0,
                pan: 0.0,
                placements: vec![StemPlacement {
                    at_bar: 8.0,
                    source_start_secs: 0.72,
                    duration_secs: 3.4,
                    pitch_semitones: 0.0,
                    gain_db: 0.0,
                    fade_in_secs: 0.02,
                    fade_out_secs: 0.12,
                    reverse: false,
                }],
            }],
        };
        let mut presets = BTreeMap::new();
        presets.insert("Keys".into(), minimal_json.to_vec());

        let rpp = build_reaper_rpp(&project, &presets, "sketch.wav").unwrap();
        assert!(rpp.contains("TEMPO 140.0000 4 4"));
        assert!(rpp.contains("VST3i: Vital (Vital Audio)"));
        assert!(rpp.contains("VST3i: sfizz (SFZTools)"));
        assert!(rpp.contains("E 0 90 3e 60"));
        assert!(rpp.contains("FILE \"choir.wav\""));

        let roundtrip: ScoreProject =
            serde_json::from_str(&serde_json::to_string(&project).unwrap()).unwrap();
        assert_eq!(
            roundtrip.reference_anchor.as_deref(),
            Some("louis_guiabern")
        );
    }
}
