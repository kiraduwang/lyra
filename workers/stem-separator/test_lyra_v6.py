import ast
import json
import hashlib
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
import soundfile as sf

import astra_director as director
import colab_ace_client as ace
from hit_critic import translation_advisories
from knob_bandit import arm_counts, choose_arm
from score_engine import measure_tuning_offset_cents, tuning_compensation_cents
from scout import dual_polarity_margin, pick_slots
from taste_ledger import auto_record_selection, harvest_golden_bars

ROOT = Path(__file__).resolve().parents[2]


def action(score, kind="patch_midi_bars"):
    return dict(score=score, action=kind, fault_layer="COMPOSITION", bar_range=[0, 4], notes="")


def test_director_cache_and_strict_limit():
    prefix = director.build_cached_prefix("rules", [0, 4], {"file_id": "file-ref"})
    first = director.build_listening_packet(prefix, {"file_id": "file-1"}, [], [], "song")
    second = director.build_listening_packet(prefix, {"file_id": "file-2"}, ["MIDI"], [], "song")
    assert first["input"][0]["content"][:2] == second["input"][0]["content"][:2]
    assert first["instructions"] == "" and first["store"] is False
    assert first["model"] == "gpt-6.3-astra" and first["reasoning"] == {"effort": "medium"}
    responses = SimpleNamespace(input_tokens=SimpleNamespace(count=lambda **kw: SimpleNamespace(input_tokens=250000)))
    responses.create = lambda **kw: pytest.fail("Oversized input reached Responses")
    with pytest.raises(ValueError, match="250,000"):
        director.listen(SimpleNamespace(responses=responses), first)
    responses.input_tokens.count = lambda **kw: SimpleNamespace(input_tokens=249999)
    responses.create = lambda **kw: SimpleNamespace(
        output_text=json.dumps(action(80)), usage=SimpleNamespace(input_tokens=249999))
    assert director.listen(SimpleNamespace(responses=responses), first)["score"] == 80
    with pytest.raises(ValueError):
        director.parse_director_action(json.dumps(dict(action(80), bar_range=[3, 3])))


def test_local_revision_gpu_lock_and_revert(tmp_path):
    baseline, good, bad = (tmp_path / name for name in ("base.wav", "good.wav", "bad.wav"))
    candidates = iter([good, bad])

    def prepare(best, proposal):
        with pytest.raises(PermissionError):
            ace.run_ace_task_async(tmp_path/"blocked.wav", {})
        with ace.remote_gpu_permission(allow_remote_gpu=True):
            with pytest.raises(PermissionError):
                ace.get_ace_url()
        return next(candidates)

    verdict = director.run_local_revision(
        baseline, prepare=prepare, verify=lambda _: True, render=lambda candidate: candidate,
        gate=lambda _: {"passed": True},
        direct=lambda candidate, _: action({baseline: 70, good: 90, bad: 40}[candidate]),
    )
    assert verdict[0] == good
    assert ace.get_ace_url("https://example.com") == "https://example.com"


def test_tuning_and_translation(tmp_path):
    rate = 48000
    t = np.arange(rate * 2) / rate
    ref, shifted, mix = [tmp_path / name for name in ("ref.wav", "shift.wav", "mix.wav")]
    sf.write(ref, .3 * np.sin(2*np.pi*440*t), rate)
    sf.write(shifted, .3 * np.sin(2*np.pi*440*2**(20/1200)*t), rate)
    assert measure_tuning_offset_cents(shifted) == pytest.approx(20, abs=1)
    assert tuning_compensation_cents(shifted, ref) == pytest.approx(-20, abs=1)
    high = .1*np.sin(2*np.pi*2000*t)
    low = .2*np.sin(2*np.pi*55*t)
    sf.write(mix, np.column_stack((low+high, low-high)), rate)
    assert {k for row in translation_advisories(mix) for k in row} == {
        "mono_sum_mid_collapse_db", "upper_bass_translation_db"}


def test_selection_and_sample_accurate_harvest(tmp_path):
    def make(run_id, value):
        folder = tmp_path / "runs" / run_id
        folder.mkdir(parents=True)
        audio = folder / "candidate.wav"
        sf.write(audio, np.full(32000, value), 8000)
        manifest = folder / "manifest.json"
        manifest.write_text(json.dumps(dict(run_id=run_id, verdict="PASS", audio_path=str(audio))))
        return manifest, audio

    winner, audio = make("one", .25)
    rejected, _ = make("two", .5)
    duplicate, _ = make("three", .25)
    assert len(auto_record_selection(winner, [rejected, duplicate], "gothic", "grip", export_dir=tmp_path)) == 2
    assert auto_record_selection(winner, [rejected], "gothic", "grip", export_dir=tmp_path) == []
    queue = json.loads((tmp_path/"pending_centroid_updates.json").read_text())
    assert [(r["polarity"], r["sha256"]) for r in queue][0] == ("pos", hashlib.sha256(audio.read_bytes()).hexdigest())
    assert queue[1]["polarity"] == "neg"
    vault = harvest_golden_bars(audio, 1, 2, 120, tmp_path/"vault")
    assert sf.info(vault).frames == 16000
    assert harvest_golden_bars(audio, 1, 2, 120, tmp_path/"vault") == vault


def test_ace_scout_bandit_and_merge(tmp_path, monkeypatch):
    source = tmp_path/"in.wav"
    sf.write(source, np.ones(8000)*.1, 8000)
    payload = ace.build_task_payload("lego", "brass", src_audio=source, lego_track="brass")
    assert payload["thinking"] is False
    assert ace.build_task_payload("complete", "backing", src_audio=source)["task_type"] == "complete"
    assert ace.build_task_payload("text2music", "test", batch_size=8, audio_codes="codes")["batch_size"] == 8
    assert dual_polarity_margin([1,0], [1,0], [1,0]) == pytest.approx(.65)
    a = dict(id="a", embedding=[1,0], score=.9)
    b = dict(id="b", embedding=[.9,.1], score=.88)
    c = dict(id="c", embedding=[0,1], score=.83)
    assert pick_slots([b,c,a]) == (a,c)
    rows = [dict(knob_arm="grip", verdict="winner", genre_lane="gothic")]
    assert arm_counts(rows, "gothic") == dict(balanced=[1,1], grip=[2,1], arc=[1,1], space=[1,1])
    assert choose_arm(rows, "gothic", SimpleNamespace(betavariate=lambda a,b: a/b)) == "grip"
    monkeypatch.syspath_prepend(str(ROOT/"scripts"))
    from lyra_lora_merge import validate_merge
    for method in ("ties", "dare_linear"):
        validate_merge(["a","b"], [.5,.5], method)
        with pytest.raises(ValueError):
            validate_merge(["a","b"], [.5,float("nan")], method)


def test_notebook_code_cells_parse():
    for path in (ROOT/"notebooks").glob("*.ipynb"):
        for i, cell in enumerate(json.loads(path.read_text(encoding="utf-8"))["cells"]):
            if cell["cell_type"] == "code":
                ast.parse("".join(cell["source"]), filename=f"{path.name} cell {i}")


def test_scout_executes_exact_budget(monkeypatch, tmp_path):
    monkeypatch.syspath_prepend(str(ROOT/"scripts"))
    import lyra_hybrid_daw as daw
    from scout_colab import run_scout
    monkeypatch.setattr(daw, "EXPORTS", tmp_path)
    assert daw.main(["--title", "Test", "--scout-n", "16", "--auto-arm"]) == 0
    plan = json.loads(next(tmp_path.glob("runs/*/scout.json")).read_text())
    assert plan["knob_arm"] in {"balanced", "grip", "arc", "space"}
    lane = plan["genre_lane"]
    requests = []
    def submit(payload, folder, deadline):
        requests.append(payload)
        paths = [folder/f"take_{len(requests)}_{i}.wav" for i in range(payload["batch_size"])]
        for path in paths:
            path.write_bytes(path.name.encode("utf-8"))
        return paths
    def evaluate(paths, deadline):
        return [dict(id=path.stem, path=path, embedding=[1,i*.08+.01], mi=4.5,
                     song=4.2, audiobox=8, hook=.8) for i,path in enumerate(paths)]
    a, b = run_scout(plan, tmp_path/"mock", {f"{lane}/mu_pos": [1,0], f"{lane}/mu_neg": [0,1]},
                     submit, evaluate, deadline=99999)
    assert [p["batch_size"] for p in requests] == [8,8,1,1,1]
    assert all(p["task_type"] == "cover" for p in requests[2:])
    assert a["id"] != b["id"]


def test_reaper_compensation_preserves_item_speed(monkeypatch, tmp_path):
    monkeypatch.syspath_prepend(str(ROOT/"scripts"))
    from lyra_hybrid_daw import _template_project
    backing, lead, output = [tmp_path/name for name in ("backing.wav", "lead.wav", "output.wav")]
    for wav in (backing, lead):
        sf.write(wav, np.zeros(8000), 8000)
    text = _template_project(ROOT/"templates/Lyra_Master.rpp", backing, lead, output, lead_cents=-20)
    assert "PLAYRATE 1 1 -0.200000 -1 0 0.0025" in text
    assert text.count("PLAYRATE 1 1 0 -1 0 0.0025") == 1
