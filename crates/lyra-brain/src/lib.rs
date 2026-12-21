//! Compact Genre Brain DNA (`brains/<genre>.brain.json`) and dual-brain blending.

use serde::{Deserialize, Serialize};
use std::collections::BTreeMap;

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct GenreBrain {
    pub name: String,
    pub avg_bpm: f32,
    pub preferred_key: String,
    pub target_lufs: f32,
    pub stereo_width: f32,
    pub swing_amount: f32,
    pub stem_target_db: BTreeMap<String, f32>,
    pub signature_chords: Vec<String>,
}

impl Default for GenreBrain {
    fn default() -> Self {
        let mut stem_target_db = BTreeMap::new();
        stem_target_db.insert("vocals".into(), 0.0);
        stem_target_db.insert("drums".into(), -1.0);
        stem_target_db.insert("bass".into(), -1.5);
        stem_target_db.insert("guitar".into(), -2.0);
        stem_target_db.insert("other".into(), -3.0);
        Self {
            name: "Modern Studio Dark".into(),
            avg_bpm: 122.0,
            preferred_key: "Dm".into(),
            target_lufs: -11.0,
            stereo_width: 0.72,
            swing_amount: 0.12,
            stem_target_db,
            signature_chords: vec!["Dm".into(), "Bb".into(), "F".into(), "A7".into()],
        }
    }
}

/// Blend two Genre Brains by weight `alpha` (0.0 = 100% A, 1.0 = 100% B).
pub fn blend_brains(a: &GenreBrain, b: &GenreBrain, alpha: f32) -> GenreBrain {
    let t = alpha.clamp(0.0, 1.0);
    let mut stem_target_db = BTreeMap::new();
    for (k, &va) in &a.stem_target_db {
        let vb = b.stem_target_db.get(k).copied().unwrap_or(va);
        stem_target_db.insert(k.clone(), va * (1.0 - t) + vb * t);
    }
    GenreBrain {
        name: format!(
            "{} ({:.0}%) + {} ({:.0}%)",
            a.name,
            (1.0 - t) * 100.0,
            b.name,
            t * 100.0
        ),
        avg_bpm: a.avg_bpm * (1.0 - t) + b.avg_bpm * t,
        preferred_key: if t < 0.5 {
            a.preferred_key.clone()
        } else {
            b.preferred_key.clone()
        },
        target_lufs: a.target_lufs * (1.0 - t) + b.target_lufs * t,
        stereo_width: a.stereo_width * (1.0 - t) + b.stereo_width * t,
        swing_amount: a.swing_amount * (1.0 - t) + b.swing_amount * t,
        stem_target_db,
        signature_chords: if t < 0.5 {
            a.signature_chords.clone()
        } else {
            b.signature_chords.clone()
        },
    }
}
