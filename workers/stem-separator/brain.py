"""Render a bounded set of arrangement edits on a new copy of the session."""
import json
from pathlib import Path
import numpy as np
import soundfile as sf


def render(job, folder):
    paths = [Path(p) for p in job["paths"]]
    info = [sf.info(p) for p in paths]
    assert 1 <= len(paths) <= 12 and all(i.channels == 2 and i.samplerate == 44100 for i in info)
    assert len(paths) == len(job["names"]) == len(job["mix"])
    rate = 44100
    length = max(i.frames for i in info)
    assert length <= 600 * rate
    lo, hi = [round(x * rate) for x in job["range"]]
    assert 0 <= lo < hi <= length + 16
    hi = min(hi, length)
    locks = [(round(n["from"] * rate), round(n["to"] * rate))
             for n in job["notes"] if n.get("decision") == "Keep"]
    edits = job["score"]["edits"]
    assert 1 <= len(edits) <= 64
    files = []
    changed = False
    for i, path in enumerate(paths):
        original, _ = sf.read(path, dtype="float32", always_2d=True)
        assert np.isfinite(original).all()
        data = np.zeros((length, 2), dtype=np.float32)
        data[:len(original)] = original
        for edit in edits:
            if edit["track"] != i + 1:
                continue
            start = max(lo, round(edit["at"] * rate))
            stop = min(hi, round((edit["at"] + edit["seconds"]) * rate))
            count = stop - start
            if count < 441:
                continue
            db = edit["db"]
            assert -60 <= db <= 6
            value = 0 if db == -60 else 10 ** (db / 20)
            if edit["source"] is None:
                part = data[start:stop] * value
            else:
                src = round(edit["source"] * rate)
                assert 0 <= src < len(original) and src + count <= len(original) + 32
                count = min(count, len(original) - src)
                stop = start + count
                part = original[src:src+count] * value
            weight = np.ones(count, dtype=np.float32)
            # Crossfade each splice and both sides of every protected passage.
            for a, b in [(start, start), (stop, stop)] + locks:
                if b < start - 882 or a > stop + 882:
                    continue
                x, y = max(a - 882, start), min(stop, b + 882)
                pos = np.arange(x, y)
                weight[x-start:y-start] *= np.clip(np.maximum(a-pos, pos-b)/882, 0, 1)
            delta = (part - data[start:stop]) * weight[:, None]
            if np.max(np.abs(delta), initial=0) > 1e-5:
                changed = True
            data[start:stop] += delta
        dst = folder / f"track-{i+1}.wav"
        sf.write(dst, data, rate, subtype="FLOAT")
        files.append(dst)
    if not changed:
        raise ValueError("No audible changes")
    (folder/"mix.json").write_text(json.dumps(job["mix"]))
    (folder/"notes.jsonl").write_text("".join(json.dumps(n)+"\n" for n in job["notes"]))
    (folder/"take.json").write_text(json.dumps({"parent": job["parent"], "score": job["score"],
                                               "range": job["range"]}))
    return files

def automate(lanes, edits, rate):
    """Apply validated Composer Brain gain rides to an N-source print."""
    tracks=list(lanes.values())
    if not 1<=len(edits)<=64:
        raise ValueError('Invalid automation count')
    for e in edits:
        if e['source'] is not None or not 1<=e['track']<=len(tracks) or not -60<=e['db']<=6:
            raise ValueError('Only bounded gain rides allowed')
        x=tracks[e['track']-1]
        a=round(e['at']*rate)
        b=min(len(x),a+round(e['seconds']*rate))
        if not 0<=a<b: raise ValueError('Invalid automation interval')
        t=np.arange(b-a)
        ramp=np.minimum(1,np.minimum(t,b-a-1-t)/(.035*rate))
        x[a:b]*=(10**(ramp*e['db']/20))[:,None]
