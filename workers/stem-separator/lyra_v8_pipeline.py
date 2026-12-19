"""Lyra V8 — Unified Zero-Friction Pipeline Orchestrator (0 CU Local CPU).

Single authoritative entrypoint replacing fragmented V6/V7 script juggling:
  1. Dissect any stereo WAV reference (`song_dissector_v8`)
  2. Compile genre-agnostic Fusion Plan (`genre_fusion_engine`)
  3. Recompose physically articulated original multi-track score (`astra_recomposer_v8`)
  4. Run bounded monotonic self-repair (`lyra_v8_studio.run_closed_loop_repair`)
  5. Synthesize instant offline acoustic preview WAV (`acoustic_preview_synth_v8`, zero REAPER needed!)
  6. Run Fail-Closed 6-Axis Hit Verification on BOTH symbolic score & rendered WAV (`hit_verifier_v8`)
  7. Persist atomic `session_graph.json` (`hook_approved_by_human=False` until explicit human approval)
     and optional `score_engine_job_v8.json` for REAPER / Colab L4 ACE-Step 1.5 XL handoff.
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPTS_DIR = REPO_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import acoustic_preview_synth_v8 as synth
import astra_recomposer_v8 as rec
import genre_fusion_engine as gfe
import hit_verifier_v8 as hv
import lyra_v8_studio as studio
import session_graph as sg
import song_dissector_v8 as dis


def run_v8_pipeline(
    reference_wav: Path | str,
    out_dir: Path | str,
    *,
    title: str = "Lyra V8 Original",
    preset_id: str = "opera_belico",
    target_key: str | None = None,
    target_bpm: float | None = None,
    target_meter: str | None = None,
    render_preview: bool = True,
    max_preview_sec: float | None = None,
    export_score_job: bool = True,
    seed: int = 20261219,
) -> dict[str, Any]:
    """Execute the complete unified Lyra V8 offline pipeline in one call (0 CU)."""
    t0 = time.perf_counter()
    ref_path = Path(reference_wav)
    run_dir = Path(out_dir)
    run_dir.mkdir(parents=True, exist_ok=True)

    # 1. 6-Layer Deep Song Dissection
    blueprint = dis.dissect_song(ref_path, hint_bpm=target_bpm, hint_meter=target_meter)

    # 2. Genre-Agnostic Fusion Plan
    fusion_plan = gfe.build_fusion_plan(blueprint, preset_id=preset_id)

    # 3. Physically Articulated Cleanroom Recomposition
    recomp = rec.recompose_from_blueprint(
        blueprint,
        title=title,
        genre_lane=preset_id,
        target_key=target_key,
        target_bpm=target_bpm,
        target_meter=target_meter,
        seed=seed,
    )

    # 4. Bounded Monotonic Self-Repair (max 2 rounds)
    recomp, sym_ver, repair_history = studio.run_closed_loop_repair(recomp, max_rounds=2)

    # 5. Instant Offline Acoustic Preview Render (zero REAPER dependency)
    preview_info: dict[str, Any] | None = None
    preview_wav: Path | None = None
    if render_preview:
        preview_wav = run_dir / "preview_v8.wav"
        preview_info = synth.render_v8_preview_wav(
            recomp, preview_wav, max_duration_sec=max_preview_sec, seed=seed
        )

    # 6. Final Fail-Closed 6-Axis Hit Verification (Symbolic + Audio + Cleanroom SHA-256)
    verification = hv.verify_recomposition_v8(
        recomp,
        rendered_wav=preview_wav,
        reference_sha256=blueprint["source_sha256"],
    )

    # 7. Persist Atomic SessionGraph + Optional ScoreEngine/REAPER Export + Manifest
    graph = sg.SessionGraph.from_dict(recomp["session_graph"])
    graph_path = graph.save_atomic(run_dir / "session_graph.json")
    score_job_name: str | None = None
    if export_score_job:
        score_job = studio.export_to_score_engine_job(recomp)
        score_job_name = "score_engine_job_v8.json"
        (run_dir / score_job_name).write_text(json.dumps(score_job, indent=2, allow_nan=False), encoding="utf-8")

    (run_dir / "blueprint_v8.json").write_text(json.dumps(blueprint, indent=2, allow_nan=False), encoding="utf-8")
    (run_dir / "fusion_plan_v8.json").write_text(json.dumps(fusion_plan, indent=2, allow_nan=False), encoding="utf-8")
    (run_dir / "recomposition_v8.json").write_text(json.dumps(recomp, indent=2, allow_nan=False), encoding="utf-8")
    (run_dir / "verification_v8.json").write_text(
        json.dumps({"symbolic_verification": sym_ver, "verification": verification, "repair_history": repair_history}, indent=2, allow_nan=False),
        encoding="utf-8",
    )

    ver_scope = "symbolic_only" if not render_preview else ("partial_audio" if max_preview_sec is not None else "full_audio")
    manifest = {
        "schema_version": "lyra_v8_pipeline_run_1.0",
        "title": title,
        "preset_id": preset_id,
        "run_dir": str(run_dir),
        "elapsed_sec": round(time.perf_counter() - t0, 3),
        "cost_cu": 0.0,
        "cleanroom_no_audio_samples": True,
        "hook_approved_by_human": graph.hook_approved_by_human,
        "verification_scope": ver_scope,
        "session_graph_path": str(graph_path),
        "preview": preview_info,
        "symbolic_verification": sym_ver,
        "verification": verification,
        "repair_history": repair_history,
        "artifacts": {
            "blueprint": "blueprint_v8.json",
            "fusion_plan": "fusion_plan_v8.json",
            "recomposition": "recomposition_v8.json",
            "score_engine_job": score_job_name,
            "session_graph": "session_graph.json",
            "verification": "verification_v8.json",
            "preview_wav": "preview_v8.wav" if preview_wav else None,
        },
    }
    (run_dir / "run_manifest_v8.json").write_text(json.dumps(manifest, indent=2, allow_nan=False), encoding="utf-8")
    return manifest


def main(argv: list[str] | None = None) -> int:
    import argparse

    ap = argparse.ArgumentParser(description="Lyra V8 Unified Pipeline CLI (0 CU Offline)")
    ap.add_argument("--reference", required=True, type=Path)
    ap.add_argument("--out-dir", required=True, type=Path)
    ap.add_argument("--title", default="Lyra V8 Original")
    ap.add_argument("--preset", default="opera_belico")
    ap.add_argument("--key", default=None)
    ap.add_argument("--bpm", type=float, default=None)
    ap.add_argument("--meter", default=None)
    ap.add_argument("--max-preview-sec", type=float, default=None)
    args = ap.parse_args(argv)

    m = run_v8_pipeline(
        args.reference,
        args.out_dir,
        title=args.title,
        preset_id=args.preset,
        target_key=args.key,
        target_bpm=args.bpm,
        target_meter=args.meter,
        max_preview_sec=args.max_preview_sec,
    )
    print(json.dumps({"run_dir": m["run_dir"], "passed": m["verification"]["passed"], "score": m["verification"]["overall_score"]}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
