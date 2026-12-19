"""Lyra V7 Opera Belico Fusion Engine (Corrido Belico x Opera / Latin Choir).

Solves the "intro/outro-only choir" problem by building a full-song antiphonal
and frequency-carved fusion blueprint grounded in a deconstructed Musical IR
(e.g., Dopamina: E Minor, 119.7 BPM, 3/4, -46 ms bass-vs-pick lag, 10.91 dB crest).

Outputs:
  1. Full-song fused section map (choir woven into Verse, Pre-Chorus, Chorus,
     Breakdown, and Climax via antiphonal call-and-response + octave lifts).
  2. Non-overlapping Frequency & Mid/Side Lane Allocation (zero mud).
  3. Dual-engine render payloads:
     - ACE-Step 1.5 XL Base (`lego`) + 5Hz LM 4B + optional ScragVAE (unwatermarked)
     - ACE-Step 1.5 XL SFT (`cover` parallel room-glue pass)
     - Optional Google Lyria 4 2-turn isolated choir stem extractor ($0.20)
  4. REAPER multitrack assembly & sidechain/dynamic-EQ spec.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List


def allocate_opera_belico_lanes(ir: Dict[str, Any]) -> Dict[str, Any]:
    """Assign strict frequency, stereo, and depth lanes to prevent choir/guitar mud."""
    lag_ms = ir.get("performance_profile", {}).get("bass_vs_pick_lag_ms", -46.0)
    crest_db = ir.get("production_dna", {}).get("crest_db", 10.91)
    headroom_trim_db = -6.0 if crest_db < 13.0 else -3.0

    return {
        "headroom_recovery_db": headroom_trim_db,
        "timing_owner": "raw_audio",
        "anchor_bass_vs_pick_lag_ms": lag_ms,
        "lanes": [
            {
                "role": "sub_octave_impact",
                "band_hz": "30-75",
                "stereo": "dead_mono (side_mid <= 0.03)",
                "depth": "front_floor",
                "notes": "Mono-locked saturated E1 (41.2 Hz) / G1 (49.0 Hz) sub hitting Beat 1 aligned to reference bass pocket.",
            },
            {
                "role": "tololoche_acoustic_bass",
                "band_hz": "85-220",
                "stereo": "mono_tight (side_mid <= 0.08)",
                "depth": "front_dry",
                "notes": "High-pass original bass stem at 85 Hz (24 dB/oct) so pluck transient cuts without colliding with sub.",
            },
            {
                "role": "latin_baritone_choir_chest",
                "band_hz": "180-550",
                "stereo": "center_narrow + wide_cathedral_tail (>1.2 kHz)",
                "depth": "mid_to_back_cathedral",
                "notes": "Staccato rhythmic Latin chant locked to 3/4 beats 1 and 3; wet stone reverb kept >400 Hz.",
            },
            {
                "role": "requinto_and_docerola_spine",
                "band_hz": "250-6000",
                "stereo": "wide_sides (+1.5 dB Side shelf at 2.5-5 kHz)",
                "depth": "front_close_mic",
                "notes": "Apply -3.0 dB dynamic EQ dip at 1.2-3.2 kHz sidechained ONLY when choir is active.",
            },
            {
                "role": "opera_soprano_and_brass_lift",
                "band_hz": "1200-8000",
                "stereo": "wide_hall (side_mid 0.35-0.45)",
                "depth": "back_ceiling",
                "notes": "Reserved for Chorus & Final Climax octave lifts so upper air expands rather than saturating early.",
            },
        ],
    }


def build_fused_arrangement_map(ir: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Build a full-track Opera Belico arrangement where choir is fused throughout."""
    key_name = ir.get("key_estimate", {}).get("key", "E Minor")
    chords = ir.get("chord_progression") or ["Em", "Em", "Em", "G", "Em", "Em"]
    base_loop = [chords[i % len(chords)] for i in range(6)]

    return [
        {
            "section": "Intro (Cathedral Ignition)",
            "bars": [1, 6],
            "chords": base_loop,
            "choir_role": "solo_baritone_drone_chant",
            "guitar_role": "filtered_requinto_enter_bar_3",
            "beat_role": "sub_swell_only_no_snare",
            "fusion_mode": "setup",
        },
        {
            "section": "Verse 1 (Antiphonal Corrido-Choir Lock)",
            "bars": [7, 18],
            "chords": base_loop + base_loop,
            "choir_role": "antiphonal_staccato_response_bars_2_4_6",
            "guitar_role": "dry_close_mic_requinto_lead_bars_1_3_5",
            "beat_role": "heavy_3_4_kick_beat1_rim_beat3_sidechain_3_5db",
            "fusion_mode": "antiphonal_call_response",
        },
        {
            "section": "Pre-Chorus (Tension Escalation)",
            "bars": [19, 24],
            "chords": ["C", "D", "Em", "G", "Am", "B7"],
            "choir_role": "rising_baritone_tenor_crescendo_all_bars",
            "guitar_role": "tremolo_requinto_wide_sides",
            "beat_role": "industrial_tom_roll_bar_24_drop_silence",
            "fusion_mode": "harmonic_build",
        },
        {
            "section": "Chorus 1 (Full Opera Belico Drop)",
            "bars": [25, 36],
            "chords": base_loop + base_loop,
            "choir_role": "full_baritone_soprano_octave_chant_all_bars",
            "guitar_role": "aggressive_requinto_counter_melody_carved_mids",
            "beat_role": "full_sub_E1_G1_impact_plus_cracking_snare_sidechain",
            "fusion_mode": "full_harmonic_fusion",
        },
        {
            "section": "Breakdown (Raw Requinto + Whispered Latin Drone)",
            "bars": [37, 42],
            "chords": base_loop,
            "choir_role": "whispered_low_latin_drone_center",
            "guitar_role": "unprocessed_solo_requinto_human_grit",
            "beat_role": "drums_muted_4_bars_reenter_bar_42",
            "fusion_mode": "dynamic_contrast",
        },
        {
            "section": "Final Climax (Double-Octave Choir + Brass + Full Sub)",
            "bars": [43, 54],
            "chords": base_loop + base_loop,
            "choir_role": "double_octave_operatic_choir_plus_staccato_chant",
            "guitar_role": "doubled_wide_requinto_plus_charcheta_stabs",
            "beat_role": "maximum_transient_punch_15db_crest_target",
            "fusion_mode": "full_climax_fusion",
            "key": key_name,
        },
        {
            "section": "Outro (Cathedral Decay)",
            "bars": [55, 60],
            "chords": ["Em", "Em", "C", "B7", "Em", "Em"],
            "choir_role": "sustaining_baritone_cadence_fade",
            "guitar_role": "final_dry_requinto_arpeggio",
            "beat_role": "single_sub_boom_bar_59_tail",
            "fusion_mode": "resolution",
        },
    ]


def compile_fusion_jobs(ir: Dict[str, Any], src_audio_name: str | None = None) -> Dict[str, Any]:
    """Compile ready-to-run payloads for ACE-Step 1.5 XL, optional Lyria 4, and REAPER."""
    bpm = round(float(ir.get("grid", {}).get("active_bpm", 120.0)), 3)
    meter = ir.get("grid", {}).get("active_meter", "3/4")
    key_name = ir.get("key_estimate", {}).get("key", "E Minor")
    if src_audio_name is None:
        src_file = ir.get("source_file", "reference.wav")
        src_audio_name = f"{Path(src_file).stem}_minus6db.wav"

    latin_lyrics = (
        "[Choir - ominous baritone Latin chant]\n"
        "Di-es i-rae\n"
        "Te-ne-brae nox\n"
        "San-guis et fer-rum\n"
        "Ex-sur-ge rex\n"
        "In um-bra mor-tis\n"
        "Di-es i-rae"
    )

    return {
        "ace_step_xl_lego_choir": {
            "dit_checkpoint": "ACE-Music/acestep-v15-xl-base",
            "lm_checkpoint": "ACE-Music/acestep-5Hz-lm-4B",
            "vae_checkpoint": "scragvae",
            "task_type": "lego",
            "thinking": False,
            "src_audio": src_audio_name,
            "bpm": bpm,
            "keyscale": key_name,
            "timesignature": meter,
            "caption": (
                "dark baritone and operatic male Latin liturgical choir chant, "
                "aggressive staccato Gregorian ritual vocals synced to 3/4 beat 1 and beat 3, "
                "cavernous stone cathedral reverb, raw cinematic grit, no drums"
            ),
            "lyrics": latin_lyrics,
            "steps": 50,
            "guidance_scale": 6.5,
            "colab_tier": "colab_l4",
            "watermarked": False,
        },
        "ace_step_xl_sft_parallel_glue": {
            "dit_checkpoint": "ACE-Music/acestep-v15-xl-sft",
            "lm_checkpoint": "ACE-Music/acestep-5Hz-lm-4B",
            "vae_checkpoint": "scragvae",
            "task_type": "cover",
            "src_audio": "reaper_rough_mix.wav",
            "reference_audio": ir.get("source_file", "Dopamina - 6 bar groove reference.wav"),
            "audio_cover_strength": 0.80,
            "bpm": bpm,
            "keyscale": key_name,
            "timesignature": meter,
            "steps": 50,
            "guidance_scale": 5.5,
            "reaper_parallel_blend_pct": 20,
            "colab_tier": "colab_l4",
            "watermarked": False,
        },
        "lyria_4_two_turn_choir_extract_optional": {
            "api_version": "v1beta",
            "model": "lyria-4",
            "response_mime_type": "audio/wav",
            "estimated_cost_usd": 0.20,
            "contains_synthid_c2pa": True,
            "turn_1_prompt": (
                f"Keep this exact {bpm} BPM {meter} {key_name} instrumental intact on its exact timeline. "
                "Do not alter the guitars, bass, or tempo. Add a dark, aggressive low-register male Latin "
                "liturgical choir chanting rhythmic staccato syllables synced to beat 1 and beat 3 of each "
                "3/4 bar, deep stone-cathedral reverb tail, menacing and raw."
            ),
            "turn_2_isolate_prompt": (
                "Isolate ONLY the male Latin choir vocal stem. Mute and remove all guitars, bass, "
                "percussion, and instruments completely, preserving the exact timeline and reverb tail."
            ),
        },
        "a100_lokr_style_adapter": {
            "base_checkpoint": "ACE-Music/acestep-v15-xl-base",
            "adapter_type": "lycoris_lokr",
            "rank": 16,
            "precision": "bfloat16",
            "dataset_requirement": "8-12 dry close-mic'd acoustic corrido + dark choir reference stems",
            "colab_tier": "colab_a100_40",
            "checkpoint_dir": "/content/drive/MyDrive/Lyra_V7/checkpoints/lokr_opera_belico",
        },
    }


def build_opera_belico_plan(ir: Dict[str, Any]) -> Dict[str, Any]:
    """Assemble the complete Opera Belico production plan from a Musical IR."""
    return {
        "schema_version": "lyra_v7_opera_belico_plan_1.0",
        "source_file": ir.get("source_file"),
        "target_genre": "Opera Belico (Aggressive 3/4 Corrido Belico x Latin Liturgical Choir)",
        "lanes": allocate_opera_belico_lanes(ir),
        "arrangement": build_fused_arrangement_map(ir),
        "render_jobs": compile_fusion_jobs(ir),
        "reaper_mix_rules": {
            "kick_to_guitar_choir_sidechain_db": -3.5,
            "sidechain_release_ms": 55,
            "guitar_dynamic_eq_carve_hz": [1200, 3200],
            "guitar_dynamic_eq_carve_db": -3.0,
            "sub_mono_crossover_hz": 140,
            "target_master_crest_db": [12.0, 15.0],
        },
    }


if __name__ == "__main__":
    import sys
    if len(sys.argv) < 2:
        print("Usage: python3 opera_belico_fusion.py <ir_json_path>")
        raise SystemExit(1)
    ir_data = json.loads(Path(sys.argv[1]).read_text())
    print(json.dumps(build_opera_belico_plan(ir_data), indent=2))
