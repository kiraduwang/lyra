"""Local Lyra render worker. Files stay in a new session directory."""
import json, os, subprocess as sp, sys
from pathlib import Path
for key in ("OMP_NUM_THREADS","MKL_NUM_THREADS","OPENBLAS_NUM_THREADS"):
    os.environ[key]="6"
os.environ.update(HF_HUB_OFFLINE="1",HTTP_PROXY="http://127.0.0.1:1",HTTPS_PROXY="http://127.0.0.1:1")
import numpy as np
import soundfile as sf
from split_worker import lower_process_priority

def ff(*args):
    p=sp.run(["ffmpeg","-hide_banner","-nostdin","-n",*map(str,args)],capture_output=True,timeout=600,
             creationflags=0x08000000,check=True)
    return p.stderr.decode("utf8","replace")

def source(path,folder):
    path=Path(path).resolve(strict=True)
    assert path.suffix.lower() in (".wav",".flac",".mp3",".opus",".m4a",".ogg",".aiff",".aif")
    assert path.is_file() and path.stat().st_size<=2**30
    wav=folder/"source.wav"
    ff("-v","error","-xerror","-protocol_whitelist","file","-i",path,"-t",601,"-vn","-ac",2,"-af","aresample=44100:filter_size=64","-c:a","pcm_f32le",wav)
    assert 4410<=sf.info(wav).frames<=44100*600
    return wav

def residual(src,parts,out):
    data,sr=sf.read(src,always_2d=True,dtype="float64")
    assert sr==44100 and data.shape[1]==2
    for p in parts:
        x,r=sf.read(p,always_2d=True,dtype="float64")
        assert r==sr and x.shape==data.shape
        data-=x
    sf.write(out,data,sr,subtype="FLOAT")

def split(path,folder):
    from split_worker import separate
    src=source(path,folder)
    files=separate(src,folder)
    residual(src,files,folder/"Ghost Air.wav")
    return files+[folder/"Ghost Air.wav"]

def measure(path,target,limit):
    base=f"loudnorm=I={target}:LRA=11:TP={limit}"
    log=ff("-i",path,"-af",base+":print_format=json","-f","null","-")
    stats=json.loads(log[log.rindex("{"):log.rindex("}")+1])
    if not all(np.isfinite(float(stats[k])) for k in ("input_i","input_tp","input_lra","input_thresh","target_offset")):
        raise ValueError("Audio too short or silent")
    return base,stats

def master(paths,gains,folder,target):
    assert target in (-14,-9) and 0<len(paths)==len(gains)<=24
    assert all(0<=g<=4 for g in gains) and any(gains)
    mix=folder/"mix.wav"
    inputs=[]; graph=""
    for i,(p,g) in enumerate(zip(paths,gains)):
        inputs+=["-protocol_whitelist","file","-f","wav","-i",p]
        graph+=f"[{i}:a]aformat=sample_fmts=dbl:channel_layouts=stereo,volume={g}:precision=double[s{i}];"
    graph+="".join(f"[s{i}]" for i in range(len(paths)))+f"amix=inputs={len(paths)}:normalize=0:duration=longest"
    ff(*inputs,"-filter_complex",graph,"-c:a","pcm_f32le",mix)
    dst=folder/"Lyra Master.wav"
    ceiling=-1.2
    for attempt in range(3):
        base,m=measure(mix,target,ceiling)
        params="".join(":measured_"+k+"="+m["input_"+k] for k in ("i","tp","lra","thresh"))
        chain=base+params+":offset="+m["target_offset"]+":linear=true,aresample=48000:filter_size=64:osf=s32:output_sample_bits=24:dither_method=triangular"
        trial=folder/f"pass-{attempt}.wav"
        ff("-i",mix,"-af",chain,"-c:a","pcm_s24le",trial)
        _,check=measure(trial,target,-1)
        peak=float(check["input_tp"])
        if peak<=-1 and abs(float(check["input_i"])-target)<=.5:
            trial.rename(dst)
            result={"lufs":float(check["input_i"]),"peak":peak}
            (folder/"meter.json").write_text(json.dumps(result))
            return result
        ceiling-=peak+1.2
    raise ValueError("True peak exceeded limit")

def project(folder, paths, names, gains, bpm, regions):
    import re, shutil
    rpp = ['<REAPER_PROJECT 0.1 "7.86/win64" 0', f'  TEMPO {float(bpm or 120)} 4 4', '  SAMPLERATE 48000 1 0','  RENDER_FILE "Reaper render"', '  RENDER_RANGE 1 0 0 18 1000', '  <RENDER_CFG','    ZXZhdxgAAA==','  >']
    clean=lambda s: re.sub(r'[^ A-Za-z0-9_.-]', '_',s)[:60]
    for i,r in enumerate(regions):
        rpp.append(f'  MARKER {i+1} {float(r["start"])} "{clean(r["name"])}" 0 0 1 B')
    for i,(p,name,gain) in enumerate(zip(paths,names,gains)):
        path=Path(p)
        if path.parent!=folder:
            path=folder/f"Audio-{i+1}.wav"
            shutil.copyfile(p,path)
        rpp.extend(['  <TRACK',f'    NAME "{clean(name)}"',f'    VOLPAN {float(gain)} 0 -1 -1 1','    <ITEM','      POSITION 0',f'      LENGTH {sf.info(path).duration}','      <SOURCE WAVE',f'        FILE "{path.name}"','      >','    >','  >'])
    (folder/"Lyra.rpp").write_text("\n".join(rpp+[">",""]))

def main(job):
    lower_process_priority()
    folder=Path(job["out"])
    folder.mkdir(parents=True,exist_ok=False)
    op=job["op"]
    if op=="anchor":
        from reference_anchor import analyze_reference
        return analyze_reference(job["path"], folder / "reference_blueprint.json")
    if op=="export":
        if "names" in job: project(folder,job["paths"],job["names"],job["gains"],job.get("bpm"),job.get("regions",[]))
        return master(job["paths"],job["gains"],folder,job["target"])
    if op=="inspect":
        files=list(map(Path,job["paths"]))
        names=job["names"]
    elif op=="import":
        files=[]
        for i,p in enumerate(job["paths"]):
            d=folder/str(i)
            d.mkdir()
            files.append(source(p,d))
        names=[Path(p).stem for p in job["paths"]]
    elif op=="split":
        files=split(job["paths"][0],folder)
        names=[p.stem for p in files]
    elif op=="compose":
        import brain
        files=brain.render(job,folder)
        names=job["names"]
    elif op=="arrange":
        from arrangement import render
        files=render(job,folder)
        names=[p.stem for p in files]
    elif op=="score":
        from score_engine import render_score_session
        files=render_score_session(job,folder)
        names=job["names"]
    else:
        raise ValueError("Unknown operation")
    result={"paths":[str(p.absolute()) for p in files],"names":names,"title":job["title"]}
    if op in ("arrange","score"):
        result.update(bpm=job.get("bpm",138),regions=job["regions"],cuts=job["cuts"])
        if "score" in job: result.update(score=job["score"],before=job.get("before"))
    if op=="compose":
        parent=job["parent"]
        if not parent.startswith("session-") or not parent[8:].isdigit(): raise ValueError("Invalid take")
        old=folder.parent/parent/"session.json"
        if old.is_file():
            info=json.loads(old.read_text())
            result.update({k:info[k] for k in ("bpm","regions","cuts","score") if k in info})
            result["before"]=job.get("before",parent)
            result["edits"]=job["score"]["edits"]
    if op=="inspect": result.update({k:job[k] for k in ("bpm","before","regions","cuts")})
    if op in ("compose","inspect","arrange"): project(folder,files,names,[g if isinstance(g,float) else 1. for g in job.get("gains",[1.]*len(files))],result.get("bpm"),result.get("regions",[]))
    result["version"]=2
    result["duration"]=max(sf.info(f).duration for f in files)
    # Logarithmic spectral energy of each real stereo stem, before the monitor gain.
    result["spectrum"]=[]
    for path in files:
        with sf.SoundFile(path) as audio:
            bins=np.geomspace(55,7040,22)
            idx=np.searchsorted(np.fft.rfftfreq(4096,1/audio.samplerate),bins)
            rows=[]
            for t in np.linspace(0,result["duration"],192,endpoint=False):
                audio.seek(min(len(audio),round(t*audio.samplerate)))
                x=audio.read(4096,always_2d=True,fill_value=0)
                fft=np.abs(np.fft.rfft(x*np.hanning(4096)[:,None],axis=0)).max(axis=1)/1024
                peak=np.maximum.reduceat(fft,idx)[:-1]
                rows.append(np.clip((20*np.log10(peak+1e-9)+75)*3.4,0,255).astype(int).tolist())
            result["spectrum"].append(rows)
    (folder/"session.json").write_text(json.dumps(result))
    if op=="score" and job.get("master"):
        master(files,[1.0]*len(files),folder,int(job.get("target",-14)))
    return result

if __name__=="__main__":
    main(json.load(sys.stdin))
