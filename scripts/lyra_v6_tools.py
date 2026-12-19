"""Shared v6 entry points for selection and local REAPER revisions."""
import argparse
import json
import math
from pathlib import Path
import re
import tempfile
import subprocess

import astra_director as director
import hit_critic
import lyras_soul
from score_engine import INSTRUMENT_RANGES, find_reaper_exe
from taste_ledger import auto_record_selection, harvest_golden_bars


def run_director_plan(path, client=None):
    """A director plan supplies prepared local RPP variants, scores and bar ranges."""
    path = Path(path).resolve()
    data = json.loads(path.read_text(encoding="utf-8"))
    resolve = lambda name: (path.parent / name).resolve()
    if client is None:
        from openai import OpenAI
        client = OpenAI()
    dossier = json.loads(resolve(data["dossier"]).read_text(encoding="utf-8"))
    prefix = director.build_cached_prefix(data["rules"], data["bar_map"], resolve(data["reference"]))
    baseline = resolve(data["baseline"])
    variants = data["variants"]
    context = {baseline: data["midi_summary"]}
    parent_ids = {baseline: "baseline"}
    attempted = set()
    root = Path(tempfile.mkdtemp(prefix="director-", dir=path.parent))

    def prepare(best, action):
        for i, variant in enumerate(variants):
            if (i not in attempted and variant["parent"] == parent_ids[best]
                    and action["action"] == variant["action"]
                    and action["bar_range"] == variant["bar_range"]):
                attempted.add(i)
                return i, variant
        raise ValueError("No prepared REAPER revision for the requested range")

    def verify(draft):
        _, variant = draft
        score = json.loads(resolve(variant["score"]).read_text(encoding="utf-8"))
        report = lyras_soul.verify_soul_composition(score, dossier, instrument_ranges=INSTRUMENT_RANGES)
        return report["passed"] and report["metrics"]["strong_beat_checked"] > 0

    def render(draft):
        i, variant = draft
        directory = root / str(i)
        directory.mkdir()
        project = directory / "candidate.rpp"
        wav = directory / "candidate.wav"
        source = resolve(variant["project"])
        content = source.read_text(encoding="utf-8")
        def absolute_media(match):
            name = match[2]
            if not Path(name).is_absolute():
                name = (source.parent / name).resolve().as_posix()
            return match[1] + '"' + name + '"'
        content = re.sub(r'(?m)^(\s*FILE\s+)"([^"]+)"', absolute_media, content)
        content, count = re.subn(r'(?m)^\s*RENDER_FILE\s+.*$', lambda _: f'  RENDER_FILE "{wav.as_posix()}"', content)
        if count != 1:
            raise ValueError("Expected one RENDER_FILE in revision project")
        content = re.sub(r'(?m)^\s*RENDER_PATTERN\s+.*$', '  RENDER_PATTERN ""', content)
        project.write_text(content, encoding="utf-8")
        subprocess.run([str(find_reaper_exe()), "-newinst", "-nosplash", "-renderproject", str(project)],
                       timeout=180, check=True)
        if not wav.is_file():
            raise ValueError("Missing REAPER print")
        context[wav] = variant["midi_summary"]
        parent_ids[wav] = variant["id"]
        return wav

    def direct(candidate, report):
        packet = director.build_listening_packet(prefix, candidate, context[candidate],
                                                 report["musical_advisories"], data["song_key"])
        return director.listen(client, packet)

    winner, action = director.run_local_revision(baseline, prepare=prepare, verify=verify,
        render=render, gate=lambda wav: hit_critic.enforce_publish_gate(wav, **data.get("gate", {})),
        direct=direct)
    print(json.dumps({"winner": str(winner), "next_action": action}))


def selection_cli(argv=None):
    parser = argparse.ArgumentParser(description="Finalize a Lyra v6 selection")
    parser.add_argument("winner", type=Path)
    parser.add_argument("rejected", nargs="*", type=Path)
    parser.add_argument("--genre-lane", required=True)
    parser.add_argument("--knob-arm", required=True)
    parser.add_argument("--rights-cleared", action="store_true")
    parser.add_argument("--golden-bars", nargs=2, type=int)
    parser.add_argument("--bpm", type=float)
    parser.add_argument("--reject-all", action="store_true")
    parser.add_argument("--beats-per-bar", type=float, default=4.0)
    args = parser.parse_args(argv)
    if args.reject_all and args.golden_bars:
        parser.error("--reject-all forbids --golden-bars")
    if not math.isfinite(args.beats_per_bar) or args.beats_per_bar <= 0:
        parser.error("--beats-per-bar must be finite and positive")
    if args.golden_bars and (
        not args.rights_cleared or args.bpm is None
        or not math.isfinite(args.bpm) or args.bpm <= 0
    ):
        parser.error("Golden-bar harvest requires --rights-cleared and positive --bpm")
    winner = None if args.reject_all else args.winner
    rejected = [args.winner, *args.rejected] if args.reject_all else args.rejected
    rows = auto_record_selection(winner, rejected, args.genre_lane, args.knob_arm,
                                 rights_cleared=args.rights_cleared)
    if args.golden_bars:
        manifest = json.loads(args.winner.read_text(encoding="utf-8"))
        root = args.winner.resolve().parents[2]
        harvest_kw = {"beats_per_bar": args.beats_per_bar} if args.beats_per_bar != 4.0 else {}
        print(harvest_golden_bars(manifest["audio_path"], *args.golden_bars, args.bpm, root/"sample_vault", **harvest_kw))
    print(f"Recorded {len(rows)} new selections")
    return 0
