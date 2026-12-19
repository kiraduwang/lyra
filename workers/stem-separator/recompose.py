"""Recomposition of beat-indexed phrases from independent local stem banks."""
from pathlib import Path
import json
import numpy as np
import soundfile as sf
from scipy import signal,ndimage
from arrangement import stretch,SR

def band(x,f,kind='highpass',order=4):
    return signal.sosfilt(signal.butter(order,f,kind,fs=SR,output='sos'),x,axis=0).astype('f')

def bank(d):
    return json.loads((Path(d)/'analysis.json').read_text())

def phrase(d,part,bar,count,bpm,shift,engine,alternates=(),beats_per_bar=4,target_beat_times_sec=None):
    m=bank(d)
    bpb=int(beats_per_bar)
    a=m['phase']+bar*bpb
    t=np.rint(np.array(m['beats'][a:a+count*bpb+1])*SR).astype(int)
    if len(t)!=count*bpb+1: raise ValueError('Source exhausted')
    path=Path(d)/(part+'.wav')
    start,stop=t[0],t[-1]
    for lo,hi in alternates:
        if lo<=bar and bar+count<=hi:
            offset=round(m['downbeats'][lo]*SR)
            start-=offset
            stop-=offset
            path=Path(d)/'cascade'
            path=next(path.glob('input_(Vocals)*.wav')) if part=='Vocals' else path/(part+'.wav')
            break
    x,r=sf.read(path,start=start,stop=stop,dtype='float32')
    if r!=SR or x.shape!=(t[-1]-t[0],2): raise ValueError('Misaligned stem')
    pitch=shift-m['cents']/100
    if target_beat_times_sec is not None:
        tb=np.asarray(target_beat_times_sec,dtype=float)
        if len(tb)!=len(t): raise ValueError('target_beat_times_sec length mismatch')
        target=np.rint((tb-tb[0])*SR).astype(int)
    else:
        target=np.rint(np.arange(len(t))*SR*60/bpm).astype(int)
    z=np.zeros((target[-1],2),'f')
    # Continuous harmonic bed. Offset changes are crossfaded around each beat.
    percussive=np.zeros_like(x)
    if engine=='hps':
        _,_,spec=signal.stft(x.T,fs=SR,nperseg=1024,noverlap=768)
        mag=np.abs(spec).mean(0)
        h=ndimage.median_filter(mag,(1,15))
        p=ndimage.median_filter(mag,(15,1))
        percussive=signal.istft(spec*(p*p/(p*p+h*h+1e-16)),fs=SR,nperseg=1024,noverlap=768)[1].T[:len(x)]
    y=stretch(x-percussive,len(z)/SR,pitch)
    old=np.rint((t-t[0])*len(y)/len(x)).astype(int)
    for i,(u,v) in enumerate(zip(target,target[1:])):
        n=v-u
        # One continuous read for stable timing, two crossfaded reads where rubato moves.
        for start,w in [(old[i],1-np.linspace(0,1,n)),(old[i+1]-n,np.linspace(0,1,n))]:
            z[u:v]+=y[np.clip(start+np.arange(n),0,len(y)-1)]*w[:,None]
        if engine=='hps':
            src=percussive[t[i]-t[0]:t[i+1]-t[0]]
            transient=signal.resample(src,round(len(src)*2**(-pitch/12)),axis=0)[:n]
            transient[-256:]*=np.linspace(1,0,256)[:,None]
            transient[:48]*=np.linspace(0,1,48)[:,None]
            z[u:u+len(transient)]+=transient
    return z,t[0]/SR

def room(x):
    # Sparse early-reflection impulse response, no additional sound source.
    ir=np.zeros((round(.34*SR),2))
    for k,delay in enumerate([.021,.033,.047,.061,.083,.114,.152,.209,.286]):
        ir[round(delay*SR),k%2]=(-.77)**k
    return signal.oaconvolve(band(x,220),ir,axes=0)[:len(x)].astype('f')

def benchmark(root,bpm):
    for i,part,bar,shift in [(0,'Vocals',0,0),(1,'Drums',8,0),(1,'Other',8,0),(2,'Guitar',8,-2),(2,'Bass',8,-2)]:
        for engine in ['r2','hps']:
            y,_=phrase(root/str(i),part,bar,16,bpm,shift,engine)
            def stats(y):
                e=np.sqrt(np.mean(band(y,2000)[:len(y)//220*220].reshape(-1,220,2)**2,(1,2)))
                return np.round([np.percentile(np.diff(e),99.5)/(np.mean(e)+1e-9),np.corrcoef(y.T)[0,1],np.mean(band(y,200,'lowpass')**2)**.5],5)
            print(part,engine,stats(y),stats(y+.13*room(y)) if i==2 else '',flush=True)
            sf.write(root/f'{part}-{engine}.wav',y,SR,subtype='FLOAT')

if __name__=='__main__':
    import sys
    benchmark(Path(sys.argv[1]),132)

def lock_hits(x,bpm):
    from quality import onsets
    peaks=onsets(x)
    if not len(peaks): return x
    out=x.copy()
    for beat in np.arange(0,len(x)/SR,60/bpm):
        j=np.argmin(abs(peaks-beat))
        delta=round((peaks[j]-beat)*SR)
        if abs(delta)>.075*SR or abs(delta)<44: continue
        # Translate the entire attack at original speed. Crossfade in the sustain.
        t=round(beat*SR)
        ids=np.arange(max(t-8200,0),min(t+8200,len(x)))
        w=np.clip((8200-abs(ids-t))/4000,0,1)
        w=.5-.5*np.cos(np.pi*w)
        out[ids]+=w[:,None]*(x[np.clip(ids+delta,0,len(x)-1)]-x[ids])
    return out


def tighten(x,bpm):
    from quality import onsets
    # Keep the best measured attack placement per beat. All alternatives retain
    # identical samples at the half-beat join. Leave syncopations alone.
    best=x.copy()
    ticks=np.arange(0,len(x)/SR,60/bpm)
    def errors(y):
        p=onsets(y)
        if not len(p):return np.full(len(ticks),np.inf)
        j=np.searchsorted(p,ticks)
        return np.minimum(abs(p[np.maximum(j-1,0)]-ticks),abs(p[np.minimum(j,len(p)-1)]-ticks))
    err=errors(best)
    for _ in range(4):
        trial=lock_hits(best,bpm)
        new=errors(trial)
        for t in ticks[(new<err)&(err<.076)]:
            a=round(t*SR)
            s=slice(max(0,a-8200),a+8200)
            best[s]=trial[s]
        err=np.minimum(new,err)
    return best


def polish(x,bpm):
    from quality import onsets
    x=tighten(x,bpm)
    ticks=np.arange(0,len(x)/SR,60/bpm)
    for strength in [.5,1.,1.5]:
        p=onsets(x)
        if not len(p):break
        for t in ticks:
            dt=p[np.argmin(abs(p-t))]-t
            if .008<abs(dt)<.065:
                # Bring a buried subdivision forward with a subtle, 40 ms attack ride.
                n=round(t*SR)
                k=np.arange(max(0,n-3800),min(len(x),n+3800))
                k=k[(k+round(dt*SR)>=0)&(k+round(dt*SR)<len(x))]
                gain=10**(strength*np.exp(-((k-n)/900)**2)/20)
                w=.5+.5*np.cos(np.pi*(k-n)/3800)
                x[k]+=w[:,None]*(gain[:,None]*x[k+round(dt*SR)]-x[k])
    return x

def compatibility(cuts,maps,bpm):
    from itertools import combinations
    rows=[]
    for a,b in combinations(cuts,2):
        if a['bank']==b['bank'] or 'Drums' in (a['stem'],b['stem']):continue
        lo=max(a['start'],b['start'])
        hi=min(a['end'],b['end'])
        if hi-lo<60/bpm:continue
        def notes(c):
            m=maps[c['bank']]
            ix=np.argmin(abs(np.asarray(m['beats'])-c['source']))+round((lo-c['start'])*bpm/60)
            v=np.array(m['chroma'][ix:ix+round((hi-lo)*bpm/60)])
            v=np.roll(v,round(c['shift']),axis=1)
            return v/np.maximum(np.linalg.norm(v,axis=1,keepdims=True),1e-8)
        rows.append([a['name'],b['name'],lo,hi,float((notes(a)*notes(b)).sum(1).mean())])
    return rows
 
def envelope(x):
    return np.sqrt(np.maximum(0,ndimage.uniform_filter1d(np.mean(x*x,axis=1),4410)))[:,None]

def overlap(a,b):
    # Shared energy in six midrange bands, measured only during joint activity.
    both=(envelope(a)[:,0]>.006)&(envelope(b)[:,0]>.006)
    if not both.any(): return None
    shared=total=0.
    for lo,hi in zip([300,500,800,1250,2000,3150],[500,800,1250,2000,3150,4000]):
        x,y=[envelope(band(s,[lo,hi],'bandpass',2))[both]**2 for s in (a,b)]
        shared+=float(np.minimum(x,y).sum())
        total+=float((x+y).sum())
    return 2*shared/max(total,1e-9)

def arrange(job,folder):
    score=job['score']
    dirs=list(map(Path,job['banks']))
    bpm=job['bpm']
    assert 60<=bpm<=210 and 1<=len(dirs)<=12
    maps=[bank(d) for d in dirs]
    (folder/'analysis.json').write_text(json.dumps(maps))
    bpb_f=float(job.get('beats_per_bar',4))
    if not bpb_f.is_integer() or bpb_f<=0: raise ValueError('Invalid source-grid beats_per_bar')
    bpb=int(bpb_f)
    anchors=job.get('target_beat_times_sec')
    total=score['sections'][-1][1]
    if anchors is not None:
        anchors=np.asarray(anchors,dtype=float)
        if anchors.ndim!=1 or len(anchors)<total*bpb+1 or not np.isfinite(anchors).all() or np.any(np.diff(anchors)<=0):
            raise ValueError('Invalid beat anchors')
        anchors=anchors-anchors[0]
    def step(bar):
        if anchors is None:
            return round(bar*bpb*60*SR/bpm)
        return round(float(np.interp(bar*bpb,np.arange(len(anchors)),anchors))*SR)
    assert 4<=total<=200 and step(total)<=600*SR
    job['regions']=[dict(name=name,start=step(a)/SR,end=step(b)/SR) for a,b,name in score['sections']]
    job['cuts']=[]
    cache={}
    lanes={}
    for name,idx,part,engine,shift,pan,events in score['lanes']:
        if part not in ('Vocals','Drums','Guitar','Other','Piano','Bass','Ghost Air') or not name.replace(' ','').isalnum(): raise ValueError('Bad stem')
        bus=np.zeros((step(total),2),'f')
        for at,src,n,db in events:
            assert 0<=at<at+n<=total and 0<=src and -60<=db<=0
            key=(src,n,at) if anchors is not None else (src,n)
            if key not in cache:
                target=None if anchors is None else anchors[at*bpb:(at+n)*bpb+1]
                x,t=phrase(dirs[idx],part,src,n,bpm,shift,engine,score.get('cascade',{}).get(name,[]),beats_per_bar=bpb,target_beat_times_sec=target)
                ref=np.percentile(envelope(x)[::441],90)
                if ref<.0005: raise ValueError('Silent phrase')
                cache[key]=(x/ref,t)
            x,t=cache[key]
            start=step(at)
            y=x[:len(bus)-start]*np.float32(10**(db/20))*np.sqrt(np.array([1-pan,1+pan],'f'))
            y[:220]*=np.linspace(0,1,220)[:,None]
            y[-2205:]*=np.linspace(1,0,2205)[:,None]
            bus[start:start+len(y)]+=y
            job['cuts'].append(dict(track=len(lanes),name=name,source=t,start=start/SR,end=(start+len(y))/SR,bank=idx,stem=part,shift=shift-maps[idx]['cents']/100))
        cache.clear()
        lanes[name]=bus
    for name,x in lanes.items():
        high=band(x,140,order=6)
        for a,b,owner in score['floor']:
            if owner==name:
                sl=slice(step(a),step(b))
                low=(x[sl]-high[sl]).mean(axis=1)
                low[:2205]*=np.linspace(0,1,2205)
                low[-2205:]*=np.linspace(1,0,2205)
                high[sl]+=low[:,None]
        lanes[name]=high
    job['cuts'].sort(key=lambda c:c['start'])
    (folder/'compatibility.json').write_text(json.dumps(compatibility(job['cuts'],maps,bpm)))
    if job.get('timing_owner','raw_audio')=='performance_transfer':
        for name in score.get('lock',[]): lanes[name]=tighten(lanes[name],bpm)
    measurements={}
    for key,target,low,high,depth in score['duck']:
        x=lanes[target]
        lead=lanes[key]
        before=overlap(x,lead)
        control=envelope(band(lead,[low,high],'bandpass'))
        gain=np.minimum(1,control/.025)*(1-10**(-depth/20))
        # Complementary subtraction with a zero-phase band avoids crossover cancellation.
        eq=signal.butter(2,[low,high],'bandpass',fs=SR,output='sos')
        x-=gain*signal.sosfiltfilt(eq,x,axis=0)
        measurements[key+' / '+target]=[before,overlap(x,lead)]
    for name in score['room']:
        lanes[name]+=.13*room(lanes[name])
    if score.get('automation'):
        from brain import automate
        automate(lanes,score['automation'],SR)
    out=[]
    for name,x in lanes.items():
        x[:4410]*=np.linspace(0,1,4410)[:,None]
        fade_len=max(1,step(total)-step(total-1))
        x[-fade_len:]*=np.linspace(1,0,fade_len)[:,None]**1.6
        x[:]=.78*x+.22*x.mean(1,keepdims=True)
        if job.get('timing_owner','raw_audio')=='performance_transfer' and name in score.get('lock',[]): x=polish(x,bpm)
        if not np.isfinite(x).all(): raise ValueError('Nonfinite mix')
        # Six decibels of mix headroom before monitor and REAPER summation.
        x*=.5
        out.append(folder/(name+'.wav'))
        sf.write(out[-1],x,SR,subtype='FLOAT')
    (folder/'masking.json').write_text(json.dumps(measurements))
    return out

