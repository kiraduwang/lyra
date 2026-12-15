"""Offline, read-only comparison of Cera premaster targets and optional REAPER template."""
import json
import tempfile
from pathlib import Path
import lyra_hybrid_daw as daw
from hit_critic import enforce_publish_gate
from score_engine import apply_impact_master_bus
import soundfile as sf
import numpy as np


def main():
    folder = daw.EXPORTS/"cera-negra-v3"
    mix = folder/"mix.wav"
    stems = {k:folder/(k+".wav") for k in ("Guitar","Choir")}
    opts = dict(intro_end_sec=6.12, climax_start_sec=18.36, section_end_sec=24.48,
                reference_audio=folder/"Cera Negra V3.wav", stem_wavs=stems)
    with tempfile.TemporaryDirectory() as tmp:
        p = Path(tmp)
        for ceiling in (-1.05, -1.20):
            wav = p/f"{ceiling}.wav"
            apply_impact_master_bus(mix, wav, true_peak_dbtp=ceiling)
            print(ceiling, json.dumps(enforce_publish_gate(wav, **opts)), flush=True)
        template = daw.REPO/"templates/Lyra_Master.rpp"
        print(daw.validate_template(template), flush=True)
        x, sr = sf.read(mix)
        sf.write(p/"silent.wav", np.zeros_like(x), sr)
        # Float trim is analysis-only. Never conceal intersample overs or stack limiters.
        daw._render_master_template(template, mix, p/"silent.wav", p/"wet.wav")
        for name in ("wet", "-1.2"):
            src = p/f"{name}.wav"
            original = enforce_publish_gate(src, **opts)
            samples, rate = sf.read(src)
            gain = -9.5-original["metrics"]["lufs"]
            matched = p/f"{name}-matched.wav"
            sf.write(matched, samples*10**(gain/20), rate, subtype="FLOAT")
            print(name, gain, json.dumps(enforce_publish_gate(matched, **opts)), flush=True)


if __name__ == "__main__":
    main()
