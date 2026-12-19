"""Lyra V7 Genre-Agnostic Fusion Engine (Data-Driven Multi-Genre Hit Factory).

Decouples the Lyra V7 pipeline from any single genre so any genre fusion can be
registered as a structured FusionPreset and executed through the exact same
Reference Deconstructor -> Astra IR -> Colab L4/A100 -> REAPER pipeline.

Ships with two verified starter presets:
  - `opera_belico`     (active first target: 3/4 Corrido Belico x Opera / Latin Choir)
  - `reggaeton_belico` (92-98 BPM 3+3+2 Dembow x Corrido Belico)
Plus `register_preset()` for adding any future genre fusion without touching core code.
"""

from __future__ import annotations

import copy
import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional


@dataclass
class FusionPreset:
    preset_id: str
    display_name: str
    target_meter: str
    target_bpm_range: List[int]
    lanes: List[Dict[str, str]]
    section_blueprint: List[Dict[str, Any]]
    ace_lego_caption: str
    ace_lego_lyrics: str
    lyria_turn1_template: str
    lyria_turn2_isolate_prompt: str
    reaper_mix_rules: Dict[str, Any]
    lokr_dataset_hint: str
    extra_tags: List[str] = field(default_factory=list)


FUSION_PRESETS: Dict[str, FusionPreset] = {}


def register_preset(preset: FusionPreset) -> None:
    """Register or override a genre fusion preset in the global registry (deep-copied)."""
    if not preset.preset_id or not preset.lanes or not preset.section_blueprint:
        raise ValueError("Preset requires preset_id, lanes, and section_blueprint")
    FUSION_PRESETS[preset.preset_id] = copy.deepcopy(preset)


def list_presets() -> List[str]:
    return sorted(FUSION_PRESETS.keys())


def _register_builtin_presets() -> None:
    register_preset(
        FusionPreset(
            preset_id="opera_belico",
            display_name="Opera Belico (Aggressive 3/4 Corrido Belico x Latin Liturgical Choir)",
            target_meter="3/4",
            target_bpm_range=[115, 130],
            lanes=[
                {
                    "role": "sub_octave_impact",
                    "band_hz": "30-75",
                    "stereo": "dead_mono (side_mid <= 0.03)",
                    "depth": "front_floor",
                    "notes": "Mono-locked saturated root/fifth sub hitting Beat 1 aligned to reference bass pocket.",
                },
                {
                    "role": "tololoche_acoustic_bass",
                    "band_hz": "85-220",
                    "stereo": "mono_tight (side_mid <= 0.08)",
                    "depth": "front_dry",
                    "notes": "High-pass original bass stem at 85 Hz (24 dB/oct) so pluck cuts without colliding with sub.",
                },
                {
                    "role": "latin_baritone_choir_chest",
                    "band_hz": "180-550",
                    "stereo": "center_narrow + wide_cathedral_tail (>1.2 kHz)",
                    "depth": "mid_to_back_cathedral",
                    "notes": "Staccato rhythmic Latin chant locked to 3/4 beats 1 and 3; wet reverb kept >400 Hz.",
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
            section_blueprint=[
                {"section": "Intro (Cathedral Ignition)", "bars": [1, 6], "fusion_mode": "setup", "choir_or_hook": "solo_baritone_drone_chant", "lead_role": "filtered_requinto_bar_3", "beat_role": "sub_swell_only"},
                {"section": "Verse 1 (Antiphonal Lock)", "bars": [7, 18], "fusion_mode": "antiphonal_call_response", "choir_or_hook": "staccato_response_bars_2_4_6", "lead_role": "dry_close_mic_requinto_bars_1_3_5", "beat_role": "heavy_3_4_kick_beat1_rim_beat3_sidechain"},
                {"section": "Pre-Chorus (Tension Escalation)", "bars": [19, 24], "fusion_mode": "harmonic_build", "choir_or_hook": "rising_baritone_tenor_crescendo", "lead_role": "tremolo_requinto_wide_sides", "beat_role": "tom_roll_bar_24_drop_silence"},
                {"section": "Chorus 1 (Full Opera Belico Drop)", "bars": [25, 36], "fusion_mode": "full_harmonic_fusion", "choir_or_hook": "baritone_soprano_octave_chant_all_bars", "lead_role": "aggressive_requinto_carved_mids", "beat_role": "full_sub_impact_plus_cracking_snare"},
                {"section": "Breakdown (Raw Grit + Cathedral Drone)", "bars": [37, 42], "fusion_mode": "dynamic_contrast", "choir_or_hook": "whispered_low_latin_drone", "lead_role": "unprocessed_solo_requinto", "beat_role": "drums_muted_4_bars_reenter_bar_42"},
                {"section": "Final Climax (Double-Octave Choir + Brass)", "bars": [43, 54], "fusion_mode": "full_climax_fusion", "choir_or_hook": "double_octave_operatic_choir_staccato", "lead_role": "doubled_wide_requinto_plus_brass_stabs", "beat_role": "max_transient_punch_15db_crest"},
                {"section": "Outro (Cathedral Decay)", "bars": [55, 60], "fusion_mode": "resolution", "choir_or_hook": "sustaining_baritone_cadence", "lead_role": "final_dry_requinto_arpeggio", "beat_role": "single_sub_boom_bar_59"},
            ],
            ace_lego_caption=(
                "dark baritone and operatic male Latin liturgical choir chant, "
                "aggressive staccato Gregorian ritual vocals synced to 3/4 beat 1 and beat 3, "
                "cavernous stone cathedral reverb, raw cinematic grit, no drums"
            ),
            ace_lego_lyrics=(
                "[Choir - ominous baritone Latin chant]\n"
                "Di-es i-rae\nTe-ne-brae nox\nSan-guis et fer-rum\n"
                "Ex-sur-ge rex\nIn um-bra mor-tis\nDi-es i-rae"
            ),
            lyria_turn1_template=(
                "Keep this exact {bpm} BPM {meter} {key} instrumental intact on its exact timeline. "
                "Do not alter the guitars, bass, or tempo. Add a dark, aggressive low-register male Latin "
                "liturgical choir chanting rhythmic staccato syllables synced to beat 1 and beat 3 of each "
                "3/4 bar, deep stone-cathedral reverb tail, menacing and raw."
            ),
            lyria_turn2_isolate_prompt=(
                "Isolate ONLY the male Latin choir vocal stem. Mute and remove all guitars, bass, "
                "percussion, and instruments completely, preserving the exact timeline and reverb tail."
            ),
            reaper_mix_rules={
                "kick_to_lead_and_layer_sidechain_db": -3.5,
                "sidechain_release_ms": 55,
                "lead_dynamic_eq_carve_hz": [1200, 3200],
                "lead_dynamic_eq_carve_db": -3.0,
                "sub_mono_crossover_hz": 140,
                "target_master_crest_db": [12.0, 15.0],
            },
            lokr_dataset_hint="8-12 dry close-mic'd acoustic corrido + dark operatic choir stems",
        )
    )

    register_preset(
        FusionPreset(
            preset_id="reggaeton_belico",
            display_name="Reggaeton Belico (92-98 BPM 3+3+2 Dembow x Corrido Belico)",
            target_meter="4/4",
            target_bpm_range=[92, 98],
            lanes=[
                {
                    "role": "dembow_kick_and_sub_floor",
                    "band_hz": "30-80",
                    "stereo": "dead_mono (side_mid <= 0.03)",
                    "depth": "front_center",
                    "notes": "Tight 3+3+2 dembow kick + mono sub owning the club floor with high crest.",
                },
                {
                    "role": "dembow_snare_and_percussion",
                    "band_hz": "180-5000",
                    "stereo": "center_snare + wide_perc_shakers (side_mid 0.30)",
                    "depth": "front_dry",
                    "notes": "High-crest dry snare cutting through syncopated requinto gaps.",
                },
                {
                    "role": "requinto_syncopated_hook",
                    "band_hz": "300-6000",
                    "stereo": "wide_doubled (side_mid 0.35)",
                    "depth": "front_close_mic",
                    "notes": "Syncopated 16th-note runs leaving pocket space around dembow snare hits.",
                },
                {
                    "role": "charcheta_brass_counter_melody",
                    "band_hz": "500-4500",
                    "stereo": "wide_sides (side_mid 0.38)",
                    "depth": "mid_room",
                    "notes": "Enters in Chorus & Post-Chorus stabs; high-passed at 200 Hz.",
                },
            ],
            section_blueprint=[
                {"section": "Intro (Exposed Requinto Hook)", "bars": [1, 4], "fusion_mode": "setup", "choir_or_hook": "none", "lead_role": "dry_acoustic_requinto_plus_tololoche", "beat_role": "zero_drums_pure_corrido"},
                {"section": "Drop / Verse 1 (Dembow Lock)", "bars": [5, 16], "fusion_mode": "groove_fusion", "choir_or_hook": "vocal_pocket_open", "lead_role": "syncopated_requinto_gaps_for_snare", "beat_role": "full_95bpm_dembow_dead_mono_sub"},
                {"section": "Chorus 1 (Brass + Wide Guitars)", "bars": [17, 28], "fusion_mode": "full_club_fusion", "choir_or_hook": "brass_charcheta_counter_melody", "lead_role": "wide_doubled_requinto", "beat_role": "heavy_dembow_plus_perc_fills"},
                {"section": "Breakdown (4-Bar Drum Strip-Back)", "bars": [29, 32], "fusion_mode": "dynamic_contrast", "choir_or_hook": "filtered_brass_swell", "lead_role": "raw_requinto_solo", "beat_role": "drums_muted_snare_fill_bar_32"},
                {"section": "Final Drop (Club Climax)", "bars": [33, 44], "fusion_mode": "full_climax_fusion", "choir_or_hook": "stacked_brass_stabs_plus_adlibs", "lead_role": "high_energy_requinto_runs", "beat_role": "max_punch_dembow_16db_crest"},
            ],
            ace_lego_caption=(
                "punchy brass charcheta and trombone counter-melody stabs, "
                "tight Latin club percussion fills synced to 95 BPM 4/4 reggaeton dembow groove, crisp studio mix"
            ),
            ace_lego_lyrics="[Instrumental]",
            lyria_turn1_template=(
                "Keep this exact {bpm} BPM {meter} {key} acoustic requinto and dembow beat intact on its timeline. "
                "Add punchy, wide brass charcheta and trombone counter-melody stabs in the chorus sections only, "
                "keeping the low end completely clean."
            ),
            lyria_turn2_isolate_prompt=(
                "Isolate ONLY the brass and percussion fill stem. Mute all guitars, bass, and main dembow drums."
            ),
            reaper_mix_rules={
                "kick_to_lead_and_layer_sidechain_db": -2.5,
                "sidechain_release_ms": 45,
                "lead_dynamic_eq_carve_hz": [800, 2400],
                "lead_dynamic_eq_carve_db": -2.0,
                "sub_mono_crossover_hz": 140,
                "target_stereo_side_mid": [0.30, 0.40],
                "target_master_crest_db": [14.0, 16.5],
            },
            lokr_dataset_hint="8-12 dry requinto + punchy reggaeton dembow club stems at 92-98 BPM",
        )
    )


_register_builtin_presets()


def build_fusion_plan(
    ir: Dict[str, Any],
    *,
    preset_id: str = "opera_belico",
    src_audio_name: Optional[str] = None,
    custom_overrides: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Compile a full genre-agnostic production plan from any Musical IR + registered preset."""
    if preset_id not in FUSION_PRESETS:
        raise KeyError(f"Unknown preset '{preset_id}'. Available: {list_presets()}")
    preset = copy.deepcopy(FUSION_PRESETS[preset_id])

    raw_bpm = ir.get("grid", {}).get("active_bpm", preset.target_bpm_range[0])
    bpm = round(float(raw_bpm), 3)
    if bpm <= 0:
        raise ValueError(f"Invalid active_bpm in IR: {raw_bpm!r}")
    meter = ir.get("grid", {}).get("active_meter", preset.target_meter)
    key_name = ir.get("key_estimate", {}).get("key", "E Minor")
    crest_db = ir.get("production_dna", {}).get("crest_db", 12.0)
    lag_ms = ir.get("performance_profile", {}).get("bass_vs_pick_lag_ms", -28.0)
    source_file = ir.get("source_file", "reference.wav")
    src_name = src_audio_name or f"{Path(source_file).stem}_headroom.wav"

    plan: Dict[str, Any] = {
        "schema_version": "lyra_v7_genre_fusion_plan_2.0",
        "preset_id": preset.preset_id,
        "target_genre": preset.display_name,
        "available_presets": list_presets(),
        "source_file": source_file,
        "lanes": {
            "headroom_recovery_db": -6.0 if crest_db < 13.0 else -3.0,
            "timing_owner": "raw_audio",
            "anchor_bass_vs_pick_lag_ms": lag_ms,
            "lanes": preset.lanes,
        },
        "arrangement": preset.section_blueprint,
        "render_jobs": {
            "ace_step_xl_lego_layer": {
                "dit_checkpoint": "ACE-Music/acestep-v15-xl-base",
                "lm_checkpoint": "ACE-Music/acestep-5Hz-lm-4B",
                "vae_checkpoint": "scragvae",
                "task_type": "lego",
                "thinking": False,
                "src_audio": src_name,
                "bpm": bpm,
                "keyscale": key_name,
                "timesignature": meter,
                "caption": preset.ace_lego_caption,
                "lyrics": preset.ace_lego_lyrics,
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
                "reference_audio": source_file,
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
            "lyria_4_two_turn_stem_extract_optional": {
                "api_version": "v1beta",
                "model": "lyria-4",
                "response_mime_type": "audio/wav",
                "estimated_cost_usd": 0.20,
                "contains_synthid_c2pa": True,
                "turn_1_prompt": preset.lyria_turn1_template.format(bpm=bpm, meter=meter, key=key_name),
                "turn_2_isolate_prompt": preset.lyria_turn2_isolate_prompt,
            },
            "a100_lokr_style_adapter": {
                "base_checkpoint": "ACE-Music/acestep-v15-xl-base",
                "adapter_type": "lycoris_lokr",
                "rank": 16,
                "precision": "bfloat16",
                "dataset_requirement": preset.lokr_dataset_hint,
                "colab_tier": "colab_a100_40",
                "checkpoint_dir": f"/content/drive/MyDrive/Lyra_V7/checkpoints/lokr_{preset.preset_id}",
            },
        },
        "reaper_mix_rules": preset.reaper_mix_rules,
    }
    if custom_overrides:
        allowed_top = {"lanes", "arrangement", "reaper_mix_rules", "render_jobs"}
        for k, v in custom_overrides.items():
            if k not in allowed_top:
                raise ValueError(f"Disallowed custom_overrides key: {k!r}")
            if isinstance(v, dict) and isinstance(plan.get(k), dict):
                plan[k].update(copy.deepcopy(v))
            else:
                plan[k] = copy.deepcopy(v)
    return plan


if __name__ == "__main__":
    import sys
    if len(sys.argv) < 2:
        print(f"Usage: python3 genre_fusion_engine.py <ir_json_path> [preset_id]\nPresets: {list_presets()}")
        raise SystemExit(1)
    ir_data = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    pid = sys.argv[2] if len(sys.argv) > 2 else "opera_belico"
    print(json.dumps(build_fusion_plan(ir_data, preset_id=pid), indent=2))
