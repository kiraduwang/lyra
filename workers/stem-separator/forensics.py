"""Offline, beat-relative source inventory. Bar phase is an accent estimate."""
import hashlib,json,sys
from pathlib import Path
import numpy as np
import soundfile as sf
from scipy import signal
import librosa as l

def analyse(path):
    x,sr=sf.read(path,dtype='float32')
    y=signal.resample_poly(x.mean(1),1,4)
    sr//=4
    tune=float(l.estimate_tuning(y=y,sr=sr,resolution=.01,n_fft=4096))
    hop=128
    o=l.onset.onset_strength(y=y,sr=sr,hop_length=hop)
    tempo,frames=l.beat.beat_track(onset_envelope=o,sr=sr,hop_length=hop,tightness=65)
    accents=np.array([max(o[max(i-4,0):i+5]) for i in frames])
    phase=int(np.argmax([np.mean(accents[i::4]) for i in range(4)]))
    beats=frames*hop/sr
    c=l.feature.chroma_stft(y=y,sr=sr,tuning=tune,n_fft=4096,hop_length=512)
    chroma=np.array([c[:,round(a*sr/512):round(b*sr/512)].mean(1) for a,b in zip(beats,beats[1:])])
    return dict(sha256=hashlib.sha256(path.read_bytes()).hexdigest(),cents=tune*100,bpm=float(np.ravel(tempo)[0]),beats=beats.tolist(),downbeats=beats[phase::4].tolist(),phase=phase,chroma=chroma.round(4).tolist())

if __name__=='__main__':
    root=Path(sys.argv[1])
    for d in sorted(root.glob('[0-9]*')):
        data=analyse(d/'source.wav')
        (d/'analysis.json').write_text(json.dumps(data,allow_nan=False))
        print(d,data['cents'],data['bpm'],data['downbeats'][:4],flush=True)
