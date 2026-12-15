"""Offline unit tests for Lyra v5 ACE-Step 1.5 LoRA Dataset, Serving & Notebook."""
from __future__ import annotations

import ast
import json
import sys
import urllib.error
from pathlib import Path
from unittest import mock

import numpy as np
import pytest
import soundfile as sf

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "scripts"))
sys.path.insert(0, str(REPO_ROOT / "workers" / "stem-separator"))

import lora_client
import lyra_lora_dataset as lld


def _make_tone_wav(path: Path, dur_sec: float = 16.0, sr: int = 44100, amp: float = 0.25) -> None:
    t = np.arange(int(dur_sec * sr)) / float(sr)
    # 140 BPM pulsing D minor triad (D3, F3, A3)
    beat_env = 0.5 + 0.5 * np.sin(2.0 * np.pi * (140.0 / 60.0) * t)
    sig = amp * beat_env * (
        0.5 * np.sin(2.0 * np.pi * 146.83 * t)
        + 0.3 * np.sin(2.0 * np.pi * 174.61 * t)
        + 0.2 * np.sin(2.0 * np.pi * 220.00 * t)
    )
    stereo = np.column_stack((sig, sig * 0.98))
    sf.write(str(path), stereo, sr, subtype="PCM_16")


def test_dataset_builder_sidecars_and_rejections(tmp_path: Path) -> None:
    raw = tmp_path / "raw"
    out = tmp_path / "ready"
    raw.mkdir()

    # 1. Valid track (44.1 kHz -> resampled to 48 kHz 24-bit stereo)
    _make_tone_wav(raw / "cera_winner.wav", dur_sec=16.0, sr=44100, amp=0.25)
    # 2. Silent track (rejected)
    _make_tone_wav(raw / "too_quiet.wav", dur_sec=16.0, sr=48000, amp=0.0005)
    # 3. Clipping track (rejected: peak > -0.3 dBFS)
    _make_tone_wav(raw / "clipped.wav", dur_sec=16.0, sr=48000, amp=0.999)
    # 4. Too short (rejected: < 12s)
    _make_tone_wav(raw / "too_short.wav", dur_sec=4.0, sr=48000, amp=0.25)

    manifest = lld.build_lora_dataset(
        input_dir=raw,
        out_dir=out,
        trigger="ceranegra_fusion",
        style_tags="dark corrido-symphonic JRPG rock",
    )

    assert manifest["accepted_count"] == 1
    assert manifest["skipped_count"] == 3
    skipped_map = {s["file"]: s["reasons"] for s in manifest["skipped"]}
    assert any("too_silent" in r for r in skipped_map["too_quiet.wav"])
    assert any("clipping_risk" in r for r in skipped_map["clipped.wav"])
    assert any("duration_too_short" in r for r in skipped_map["too_short.wav"])

    # Check 48 kHz 24-bit stereo WAV + official sidecars
    info = sf.info(str(out / "cera_winner.wav"))
    assert info.samplerate == 48000
    assert info.channels == 2
    assert info.subtype == "PCM_24"

    sidecar = json.loads((out / "cera_winner.json").read_text(encoding="utf-8"))
    assert sidecar["caption"].startswith("ceranegra_fusion, dark corrido-symphonic JRPG rock")
    assert isinstance(sidecar["bpm"], int) and 70 <= sidecar["bpm"] <= 185
    assert sidecar["timesignature"] == "4/4"
    assert (out / "cera_winner.lyrics.txt").read_text(encoding="utf-8").strip() == "[Instrumental]"
    assert (out / "annotations.csv").is_file()
    assert (out / "dataset_manifest.json").is_file()


def test_prepend_trigger_is_idempotent() -> None:
    assert lora_client.prepend_trigger("dark rock", "ceranegra_fusion") == "ceranegra_fusion, dark rock"
    assert (
        lora_client.prepend_trigger("ceranegra_fusion, dark rock", "ceranegra_fusion")
        == "ceranegra_fusion, dark rock"
    )


def test_load_lora_validation_and_http_error() -> None:
    with pytest.raises(ValueError):
        lora_client.load_lora("", scale=0.75, base_url="https://example.trycloudflare.com")
    with pytest.raises(ValueError):
        lora_client.load_lora("/content/adapter", scale=2.5, base_url="https://example.trycloudflare.com")

    err = urllib.error.HTTPError(
        url="https://example.trycloudflare.com/lyra_lora_load",
        code=404,
        msg="Not Found",
        hdrs=None,
        fp=None,
    )
    err.read = lambda: b"adapter path not found"  # type: ignore
    with mock.patch("urllib.request.urlopen", side_effect=err):
        with pytest.raises(RuntimeError, match="HTTP 404"):
            lora_client.load_lora("/bad/path", scale=0.75, base_url="https://example.trycloudflare.com")


def test_lora_training_notebook_valid_json_and_ast() -> None:
    nb_path = REPO_ROOT / "notebooks" / "lyra_ace_step_15_lora_train.ipynb"
    nb = json.loads(nb_path.read_text(encoding="utf-8"))
    assert len(nb["cells"]) == 5
    full_src = ""
    for idx, cell in enumerate(nb["cells"]):
        src = "".join(cell["source"])
        ast.parse(src)
        full_src += "\n" + src
    assert "torch.cuda.empty_cache()" in full_src
    assert "vram_gb >= 40.0" in full_src
    assert "SEEDS = [42, 61, 80, 99]" in full_src
    assert "/v1/lora/load" in full_src
    assert "/v1/lora/scale" in full_src
