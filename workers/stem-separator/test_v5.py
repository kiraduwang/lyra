import ast
import json
from pathlib import Path
import sys
from unittest.mock import patch

import numpy as np
import pytest
import soundfile as sf

import colab_ace_client as client
import hit_critic as critic
import lyras_soul as soul
from timebase import TimeRange, measure_onset_deviation_ms
from taste_ledger import append_entry

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT/"scripts"))
import lyra_hybrid_daw as daw


def test_gate_manifest_breaker(tmp_path):
    failed = soul.require_verified_midi({"passed": False})
    gate = critic.enforce_publish_gate(tmp_path/"missing.wav", soul_report=failed)
    assert gate["verdict"] == "FAIL" and failed["hard_failure"] in gate["hard_failures"]
    assert not any(gate["measurement_completeness"].values())
    critic.write_run_manifest(tmp_path, "id", gate)
    with pytest.raises(FileExistsError):
        critic.write_run_manifest(tmp_path, "id", {})
    b = critic.CircuitBreaker()
    b.strike("a","b")
    b.strike("a","c")
    with pytest.raises(RuntimeError) as err:
        b.strike("a","b")
    assert len(str(err.value).splitlines()) == 5


def test_grid():
    span = TimeRange.parse("5-8", 120)
    assert (span.start_bar, span.end_bar, span.start_sec, span.section_end_sec)==(4,8,8,16)
    assert TimeRange(4,8,120,1).eof_with_tail_sec == 17
    x = np.zeros(3000)
    x[[950,1010,2010]] = 1
    report = measure_onset_deviation_ms(x,[1,2], sr=1000, nominal=True)
    assert not report["beat_grid_verified"] and report["p90_ms"] == pytest.approx(10)


def test_pdc_and_missing_fx(tmp_path):
    dry = np.eye(100,2)
    assert daw.check_null_and_pdc(dry,dry*.8,48000)["pdc_ms"]==0
    for bad in (dry, np.roll(dry,48,axis=0), dry*0):
        with pytest.raises(ValueError):
            daw.check_null_and_pdc(dry,bad,48000)
    p = tmp_path/"missing.rpp"
    p.write_text("BYPASS 1 0 0")
    with pytest.raises(ValueError):
        daw.validate_template(p)


def test_repaint_retry(tmp_path):
    wav = tmp_path/"x.wav"
    sf.write(wav,np.zeros((48000,2)),48000)
    payload = client.build_task_payload("repaint","test",src_audio=wav,repainting_end=1)
    with patch.object(client,"_http_json",side_effect=[TimeoutError(),TimeoutError(),
            (200,b'{"task_id":"abc"}',{}),(200,wav.read_bytes(),{})]) as send:
        client.run_ace_task_async(tmp_path/"y.wav",payload,base_url="http://127.0.0.1")
    assert send.call_count == 4
    assert {c.kwargs["payload"]["idempotency_key"] for c in send.call_args_list[:3]} == {payload["idempotency_key"]}


def test_null_and_dna(tmp_path):
    a,b = tmp_path/"a.wav",tmp_path/"b.wav"
    x = np.random.default_rng(42).normal(0,.12,(96000,2))
    sf.write(a,x,48000,subtype="FLOAT")
    x[0] += .01
    x[24000] += 1
    sf.write(b,x,48000,subtype="FLOAT")
    report = critic.verify_repaint_acceptance(a,b,.5,1,reference_audio=a,stem_wavs={"Guitar":a,"Choir":b})
    assert {"outside_null","seam"} <= set(report["hard_failures"])
    assert any("reference_dna_delta" in n for n in report["musical_advisories"])
    assert any("masking" in n for n in report["musical_advisories"])


def test_ledger(tmp_path):
    ledger=tmp_path/"ledger.jsonl"
    for i in range(2):
        append_entry(ledger,run_id=str(i),manifest_path="manifest",verdict="PASS",rights_cleared=False,
                     audio_path="a.wav",lora_path=None,seed=42,master_chain="native",metrics={})
    assert len(ledger.read_text().splitlines())==2


def test_server_retry_cache():
    import asyncio
    import types
    from unittest.mock import Mock
    nb = json.loads((ROOT/"notebooks/lyra_ace_step_15_colab_l4.ipynb").read_text(encoding="utf-8"))
    tree = ast.parse("".join(nb["cells"][3]["source"]))
    fn = next(node for node in tree.body if getattr(node,"name",None)=="lyra_submit")
    fn.decorator_list = []
    req = Mock()
    req.post.return_value.json.return_value = {"task_id":"one"}
    ns = dict(Request=object, Header=lambda **kw:None, _check_auth=lambda x:None,
              ACE_INTERNAL_URL="unused", MAX_BODY_BYTES=10000, ALLOWED_TASKS={"repaint"},
              ACE_MODEL="xl", requests=req, json=json, re=__import__("re"), submitted={})
    exec(compile(ast.Module(body=[fn],type_ignores=[]), "cell3","exec"), ns)
    async def body():
        return json.dumps({"task_type":"repaint","idempotency_key":"a"*64,"model":"xl"}).encode()
    for _ in range(3):
        result = asyncio.run(ns["lyra_submit"](types.SimpleNamespace(body=body)))
        assert result["task_id"]=="one"
    req.post.assert_called_once()


def test_notebooks():
    for suffix in ("colab_l4","lora_train"):
        nb=json.loads((ROOT/f"notebooks/lyra_ace_step_15_{suffix}.ipynb").read_text(encoding="utf-8"))
        for cell in nb["cells"]:
            if cell["cell_type"]=="code":
                ast.parse("".join(cell["source"]))
