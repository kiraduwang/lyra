"""Vesper. A 138 BPM stem arrangement for the Requiem and corrido reference pair.
All pitched events, attacks and ambience derive from separated recordings.
"""
import subprocess as sp
from pathlib import Path
import soundfile as sf
import numpy as np
from scipy import signal
from studio import split,residual

SR=44100
BAR=240/138
N=round(SR*BAR*98)
def frame(b):
    return round(SR*BAR*b)

def filt(x,f,kind="highpass"):
    return signal.sosfilt(signal.butter(2,f,btype=kind,fs=SR,output="sos"),x,axis=0)

def stretch(x,seconds,shift):
    rate=len(x)/SR/seconds
    chain=f"rubberband=tempo={rate:.8f}:pitch={2**(shift/12):.8f}:channels=together:transients=mixed:window=standard:formant=preserved"
    p=sp.run(["ffmpeg","-v","error","-f","f32le","-ar","44100","-ac","2","-i","pipe:0","-af",chain,"-f","f32le","pipe:1"],
             input=x.astype("<f4").tobytes(),capture_output=True,check=True,timeout=90,creationflags=0x08000000)
    return np.frombuffer(p.stdout,dtype="<f4").reshape(-1,2).copy()

def tracks(job,folder):
    if job.get("stems"):
        for i,path in enumerate(job["stems"]):
            d=Path(path)
            files=[next(d.glob("source_("+n+")_htdemucs_6s.wav")) for n in ("Vocals","Guitar","Bass","Drums","Piano","Other")]
            residual(d/"source.wav",files,folder/f"Residual-{i}.wav")
            yield files
    else:
        # The first input supplies choir, second supplies plucked rhythm.
        paths=sorted(job["paths"],key=lambda p:"requiem" not in str(p).lower())
        for i,p in enumerate(paths):
            d=folder/str(i)
            d.mkdir()
            yield split(p,d)[:6]

def render(job,folder):
    if "score" in job:
        from recompose import arrange
        return arrange(job,folder)
    choir,band=tracks(job,folder)
    cache={}
    origins={}
    cuts=[]
    files=[]
    def read(p):
        a,sr=sf.read(p,always_2d=True,dtype="float32")
        assert sr==SR and a.shape[1]==2 and np.isfinite(a).all()
        return a
    def clip(tag,start,seconds,bars,shift=0):
        key=(tag,start,seconds,bars,shift)
        if key not in cache:
            st=round(start*SR)
            x=source[st:st+round(seconds*SR)]
            if len(x)<SR*.08:
                raise ValueError("Vesper needs longer references")
            y=stretch(x,bars*BAR,shift)
            cache[key]=y
            origins[id(y)]=(tag,st/SR,shift)
        return cache[key]
    def place(x,bar,db=0,pan=0,tail=.032,attack=.006):
        at=frame(bar)
        tag,src,shift=origins[id(x)]
        cuts.append(dict(name=tag,track=len(files),source=src,start=at/SR,end=min(N,at+len(x))/SR,shift=shift))
        z=x[:N-at].copy()
        n=len(z)
        if not n:return
        a=min(round(attack*SR),n)
        b=min(round(tail*SR),n)
        z[:a]*=np.linspace(0,1,a)[:,None]
        z[-b:]*=np.linspace(1,0,b)[:,None]
        bus[at:at+n]+=z*10**(db/20)*np.sqrt([1-pan,1+pan])
    def save(name,low,level):
        x=filt(bus,low)
        # Calibrate to the loudest sustained half-second, preserving internal phrasing.
        chunks=x[:len(x)//22050*22050].reshape(-1,22050,2)
        rms=np.max(np.mean(chunks**2,axis=(1,2)))**.5
        x*=min(4,10**(level/20)/max(rms,1e-6))
        files.append(folder/(name+".wav"))
        sf.write(files[-1],x,SR,subtype="FLOAT")
        bus.fill(0)
    bus=np.zeros((N,2),dtype=np.float64)
    source=read(choir[0])
    # Long-form Vesper. One eight-bar cycle runs through vocal and choral sections.
    # A bass pedal holds D under the mass. The corrido's responses move through
    # G minor, B flat and A. Refrains retain the pickup across the section boundary.
    def lane(index):
        return read(band[index])
    def band_phrase(tag,at,start,bars,db,pan=0):
        place(clip(tag,start,bars*1.5,bars,-2),at,db,pan,tail=.052,attack=.009)
    def ride(points):
        positions,db=zip(*points)
        for a,b,l,r in zip(positions,positions[1:],db,db[1:]):
            first,last=frame(a),frame(b)
            bus[first:last]*=np.linspace(10**(l/20),10**(r/20),last-first)[:,None]
    def choir_line(tag):
        for at,src,sec,bars,db in [
          (0,.71,3.08,2,-7),(6,6.85,3.06,2,-9),
          (15,.71,1.54,1,-12),(23,6.85,1.54,1,-9),
          (24,33.13,6.2,4,-6),(28,39.33,5.4,3.5,-4),
          (32,.71,10.78,7,0),(40,33.13,6.2,4,-1),(44,6.85,4.62,3,-1),
          (55,.71,1.54,1,-11),(63,6.85,1.54,1,-10),
          (64,78.02,6.25,4,-3),(68,84.27,5.91,3.76,-2),
          (72,.71,10.78,7,0),(80,33.13,6.2,4,0),(84,6.85,4.62,3,0),
          (88,.71,6.14,4,-2),(92,104.94,4.12,4.6,-2)]:
            place(clip(tag,src,sec,bars),at,db,tail=.115,attack=.014)
    source=read(choir[0])
    choir_line("mass")
    save("Choir",105,-15)
    cache.clear()
    source=lane(0)
    # Keep lines intact. Lead enters with a pickup before each verse.
    for at,src in [(7.75,38.69),(47.75,110.69)]:
        place(clip("lead",src,24.34,16.2267,-2),at,0,tail=.12,attack=.026)
    save("Lead",92,-16)
    cache.clear()
    source=read(choir[5])+read(choir[1])+read(choir[4])
    choir_line("strings")
    for at in [8,16,48,56]:
        place(clip("strings",.71,6.14,4),at,-10,-.12,tail=.27)
    save("Orchestra",95,-21)
    cache.clear()
    source=lane(1)
    for at,start,bars,db in [(0,3.04,8,-3),(8,39.065,16,0),(24,27.065,8,0),
            (32,15.065,8,-3),(40,27.065,8,-2),(48,111.065,16,0),
            (64,3.04,8,-6),(72,15.065,8,-2),(80,27.065,8,-1),(88,3.04,4,-1)]:
        band_phrase("guitar",at,start,bars,db,.22)
    ride([(0,-6),(2,0),(31.5,0),(31.92,-24),(32,0),(63,0),(64,-9),(67,-8),(71.5,1),(72,0),(91,0),(92,-5)])
    save("Requinto",122,-21)
    cache.clear()
    for bar,start in [(2,15.065),(28,27.065),(44,39.065),(66,9.04),(84,15.065)]:
        band_phrase("answer",bar,start,2,-3,-.3)
    save("Answer",160,-22)
    cache.clear()
    source=lane(5)
    for at,start,bars,db in [(4,9.04,4,-7),(8,39.065,16,-7),(24,27.065,8,-2),
         (32,15.065,8,-4),(40,27.065,8,-3),(48,111.065,16,-6),(68,9.04,4,-4),
         (72,15.065,8,-3),(80,27.065,8,0),(88,3.04,4,-5)]:
        band_phrase("band",at,start,bars,db,-.28)
    ride([(0,0),(31.5,0),(31.94,-36),(32,0),(63,0),(64,-16),(68,-7),(71.6,0),(71.9,-26),(72,0)])
    save("Brass and band",168,-22)
    cache.clear()
    source=lane(2)
    for at,start,bars,db in [(4,9.04,4,-4),(8,39.065,16,-1),(24,27.065,8,0),
         (48,111.065,16,-1),(68,9.04,4,-3),(88,3.04,4,-1)]:
        band_phrase("bass",at,start,bars,db)
    for at in [32,40,72,80]:
        for j in range(4):
            place(clip("pedal",3.016,1.485,.995,-2),at+j,-1)
        band_phrase("bass",at+4,9.04,4,-1)
    place(clip("pedal",3.016,1.485,1.24,-2),92,0,tail=.28)
    bus[:]=filt(bus.mean(axis=1,keepdims=True),290,"lowpass")
    ride([(0,0),(31.4,0),(31.82,-40),(32,0),(63.5,0),(64,-25),(68,-6),(71.35,0),(71.82,-40),(72,0)])
    save("Tuba and bass",32,-19)
    cache.clear()
    source=lane(3)
    # A single pulse survives every handoff except the exposed bridge.
    for at in range(0,92,8):
        band_phrase("percussion",at,27.065 if at%16==0 else 15.065,4 if at==88 else 8,-2)
    ride([(0,-32),(3.5,-17),(4,-4),(8,-2),(23,-2),(30,1),(31.6,0),(31.93,-30),(32,1),
          (47,1),(48,-3),(62,-2),(64,-34),(67,-32),(68,-6),(71.5,1),(71.9,-28),(72,2),(87,2),(88,-3),(92,-12)])
    source=read(choir[3])
    for at in (7.75,23.75,31.75,39.75,47.75,63.75,71.75,79.75,87.75,91.75):
        place(clip("hit",24.63,.37,.245),at,-2)
    # Repeat the same recorded pickup before each chorus and leave a breath on beat four.
    for bar in (31,71):
        for j in range(3):
            place(clip("pickup",24.63,.37,.102),bar+.375+j*.125,-9+j*2)
    save("Percussion",48,-23)
    cache.clear()
    # One diffuse return and dotted echoes carry the tails over musical cuts.
    for i in (0,1,3,4,5):
        x=filt(read(files[i]),365)
        for j in range(1,6):
            delay=frame(j*3/16)
            bus[delay:]+=x[:-delay,::(-1 if j%2 else 1)]*(.41**j)*(.45 if i==1 else 1.)
        for j in range(1,15):
            delay=round(SR*(.017+j*.0137))
            bus[delay:]+=x[:-delay,::(-1 if j%2 else 1)]*(.084*(-.92)**j)
    bus[:]=filt(bus,5900,"lowpass")
    save("Hall and echo",300,-31)

    mix=sum(read(p) for p in files)
    trim=min(1.,.84/np.max(np.abs(mix)))
    for p in files:sf.write(p,read(p)*trim,SR,subtype="FLOAT")
    rpp=['<REAPER_PROJECT 0.1 "7.86/win64" 0','  TEMPO 138 4 4','  SAMPLERATE 44100 1 0','  RENDER_FILE "Reaper render"','  RENDER_RANGE 1 0 0 18 1000','  <RENDER_CFG','    ZXZhdxgAAA==','  >']
    regions=[(0,"Prelude"),(8,"Verse I"),(24,"Lift"),(32,"Chorus"),(48,"Verse II"),(64,"Bridge"),(72,"Return"),(88,"Coda")]
    job["regions"]=[dict(name=t,start=frame(b)/SR,end=frame(regions[i+1][0] if i+1<len(regions) else 98)/SR) for i,(b,t) in enumerate(regions)]
    job["cuts"]=sorted(cuts,key=lambda c:c["start"])
    for i,(bar,title) in enumerate(regions):
        rpp.append(f'  MARKER {i+1} {bar*BAR} "{title}" 0 0 1 B')
    for p in files:
        rpp.extend(['  <TRACK',f'    NAME "{p.stem}"','    VOLPAN 1 0 -1 -1 1','    <FXCHAIN','      BYPASS 0 0 0','      <JS "filters/dc_remove" ""','      >','    >','    <ITEM','      POSITION 0',f'      LENGTH {N/SR}',f'      NAME "{p.stem}"','      <SOURCE WAVE',f'        FILE "{p.name}"','      >','    >','  >'])
    (folder/"Vesper.rpp").write_text("\n".join(rpp+[">",""]))
    return files
