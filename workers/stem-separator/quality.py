import json,sys,re,subprocess
from pathlib import Path
import numpy as np,soundfile as sf
from scipy import signal
from recompose import band
def pitch(x,r,bass=False):
    # Circular average of interpolated tonal peaks, capped per frame.
    y=signal.resample_poly(x.mean(1),1,4)
    a=np.lib.stride_tricks.sliding_window_view(y,8192)[::2048]
    s=np.abs(np.fft.rfft(a*np.hanning(8192),axis=1)[:,0:1050])
    i,j=np.where((s[:,1:-1]>s[:,:-2])&(s[:,1:-1]>s[:,2:])&(s[:,1:-1]>.25*s.max(1)[:,None])&(s[:,1:-1]>1))
    j+=1
    l,c,h=[np.log(s[i,j+k]+1e-10) for k in [-1,0,1]]
    f=(j+.5*(l-h)/(l+h-2*c))*r/32768
    keep=((f>32)&(f<130)) if bass else ((f>110)&(f<1300))
    z=np.average(np.exp(2j*np.pi*12*np.log2(f[keep]/440)),weights=s[i,j][keep])
    return round(float(np.angle(z)*50/np.pi),2)
def onsets(x):
    e=band(x,1400)
    y=np.mean(e[:len(e)//88*88].reshape(-1,88,2)**2,(1,2))
    flux=np.diff(np.sqrt(y))
    pk=signal.find_peaks(flux,distance=65,prominence=np.quantile(flux,.97))[0]
    return (pk+1)*88/44100
def audit(d,wav):
    meta=json.loads((d/'session.json').read_text())
    res={}
    x,r=sf.read(wav,dtype='float32')
    assert r==48000 and sf.info(wav).subtype=='PCM_24' and np.isfinite(x).all() and abs(x).max()<1
    res['correlation']=[round(np.corrcoef(y.T)[0,1],4) for y in [x,signal.sosfilt(signal.butter(6,120,fs=r,output='sos'),x,axis=0)]]
    log=subprocess.run(['ffmpeg','-hide_banner','-i',str(wav),'-af','ebur128=peak=true','-f','null','-'],capture_output=True).stderr.decode(errors='ignore')
    times=np.array(re.findall(r't:\s*([\d.]+).*?S:\s*([-\d.]+)',log),float)
    res['short_term']={g['name']:round(float(np.median(times[(times[:,0]>g['start']+3)&(times[:,0]<g['end']),1])),2) for g in meta['regions']}
    res['meter']=log.split('Summary:')[-1].split('[out#')[0].strip()
    res['lift']=round(res['short_term']['Chorus']-res['short_term']['Verse'],2)
    res['lra']=float(re.search(r'LRA:\s+([\d.]+) LU',res['meter'])[1])
    res['master']=json.loads((wav.parent/'meter.json').read_text())
    o={}
    for name,p in zip(meta['names'],meta['paths']):
        y,s=sf.read(p,dtype='float32')
        if name in ('Choir','Brass','Requinto','Tuba','Strings'):res[name]=pitch(y,s,name=='Tuba')
        if name in ('Requinto','War drums'):o[name]=onsets(y)
    beats=np.arange(0,len(x)/r,60/meta['bpm'])
    near=np.array([[min(a,key=lambda t:abs(t-b))-b for b in beats] for a in o.values()])
    active=np.max(abs(near),axis=0)<.06
    err=np.diff(near[:,active],axis=0)*1000
    res['paired_attacks']=int(active.sum())
    res['onset_rms_ms']=round(float(np.mean(err**2)**.5),2)
    selected=np.flatnonzero(active)%4==0
    res['downbeat_rms_ms']=round(float(np.mean(err[:,selected]**2)**.5),2) if selected.any() else None
    res['downbeats']=int(selected.sum())
    res['masking']=json.loads((d/'masking.json').read_text())
    with sf.SoundFile(wav.parent/'mix.wav') as mix:
        res['monitor_peak']=float(max(np.max(abs(block)) for block in mix.blocks(blocksize=65536)))
    res['checks']={
        'tuning':max(abs(res[n]) for n in ['Choir','Requinto','Brass','Tuba','Strings'])<=5,
        'timing':res['onset_rms_ms']<=15 and res['downbeats']>0 and res['downbeat_rms_ms']<=15,
        'phase':res['correlation'][0]>=.30 and res['correlation'][1]>=.70,
        'level':abs(res['master']['lufs']+14)<=.5 and res['master']['peak']<=-1,
        'range':6<=res['lra']<=11 and 2<=res['lift']<=4.5,
        'monitor':res['monitor_peak']<1,
        'overlap':all(v[1]<v[0] for k,v in res['masking'].items() if k.startswith('Choir /'))}
    res['checks']={k:bool(v) for k,v in res['checks'].items()}
    print(json.dumps({k:v for k,v in res.items() if k!='meter'}))
    (d/'quality.json').write_text(json.dumps(res,indent=2))
if __name__=='__main__':audit(Path(sys.argv[1]),Path(sys.argv[2]))

