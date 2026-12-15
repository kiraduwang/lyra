"""Local Lyra's Soul revision of an intact performance, driven by a JSON edit list."""
import json
import subprocess
from pathlib import Path

import numpy as np
import soundfile as sf
from scipy import signal

import lyras_soul as soul
from score_engine import INSTRUMENT_RANGES, apply_impact_master_bus, overdub_lead_on_intact_master
import hit_critic
import shutil
import uuid
from timebase import TimeRange


def print_master(output, bar, alignment=None, arcs=None, reports=()):
    master = output / "candidate.wav"
    apply_impact_master_bus(output/"mix.wav", master, true_peak_dbtp=-1.20)
    interval = TimeRange(0, 16, 240/bar, 1.1)
    gate = hit_critic.enforce_publish_gate(
        master, intro_end_sec=4*bar, climax_start_sec=12*bar, section_end_sec=interval.section_end_sec,
        onset_error_ms=max(map(abs, alignment)) if alignment else None,
        automation_verified=bool(arcs and reports) and all(
            not any("pre_drop" in w for w in r["warnings"]) for r in reports),
        advisories=[{"proxy_clashes": r["metrics"]["strong_beat_clashes"]} for r in reports],
        stem_wavs={k: output/(k+".wav") for k in (arcs or {}) if (output/(k+".wav")).exists()})
    if gate["passed"]:
        master = master.rename(output/"Master.wav")
    manifest = hit_critic.write_run_manifest(output.parents[1], output.name, dict(gate, audio_path=str(master)))
    if not gate["passed"]:
        raise RuntimeError(gate["failures"])
    print(f"PUBLISHED_MANIFEST={manifest}")
    from taste_ledger import append_entry
    append_entry(Path(__file__).resolve().parents[1]/"exports/taste_ledger.jsonl",
                 run_id=output.name, manifest_path=output/"manifest.json", verdict=gate["verdict"],
                 rights_cleared=False, audio_path=master, lora_path=None, seed=None,
                 master_chain="native", metrics=gate["metrics"])


RATE = 48000


def read(path):
    x, rate = sf.read(path, always_2d=True, dtype="float32")
    if rate != RATE:
        x = signal.resample_poly(x, RATE, rate, axis=0)
    if not np.isfinite(x).all() or x.shape[1] != 2:
        raise ValueError(path)
    return x


def attacks(x):
    _, times, spectrum = signal.stft(x.mean(axis=1), RATE, nperseg=1440, noverlap=1320)
    flux = np.maximum(0, np.diff(np.log1p(200 * abs(spectrum)), axis=1)).sum(axis=0)
    peaks = signal.find_peaks(flux, distance=44, prominence=np.percentile(flux, 65) * .4)[0]
    return times[peaks + 1], flux[peaks]


def inspect(folder, filenames):
    for name in filenames:
        times, weights = attacks(read(folder / name))
        print(name, sorted(times[weights.argsort()[-28:]].round(4).tolist()))

def dominant_note(x):
    mono = x.mean(axis=1)
    spectrum = abs(np.fft.rfft(mono * np.hanning(len(mono)), RATE))
    frequencies = signal.find_peaks(spectrum[:1600])[0]
    frequencies = frequencies[frequencies >= 95]
    if not len(frequencies):
        return None
    peak = frequencies[spectrum[frequencies].argmax()]
    return int(round(69 + 12 * np.log2(peak / 440)))


def revise(folder, plan):
    bpm = plan['bpm']
    bar = 240 / bpm
    offset = plan['offset']
    output = folder
    output.mkdir(exist_ok=True)
    bed = read(folder / plan['backing'])[round(offset * RATE):]
    times, weights = attacks(bed)
    sf.write(output / 'bed.wav', bed, RATE, subtype='FLOAT')
    dossier = soul.build_soul_dossier(repo_root=Path.cwd(), theory=dict(bpm=bpm, bars=16, chorus_bar=8),
        stem_wavs={'Backing': output / 'bed.wav'}, bpm=bpm, vocal_rule='Instrumental', ripped_vocals_only=True)
    chords = dossier['stem_harmonic_maps']['Backing']['bars'][:16]
    print([b['chord'] for b in chords])
    dossier['verifier_thresholds'].update(require_harmonic_coverage=True, max_strong_beat_clash_ratio=.15)
    sources = {name: read(folder.parents[1] / name) for name in plan['sources']}
    layers, notes, alignment = [], [], []
    used = set()
    for entry in plan['phrases']:
        name, start, length, bar_id = entry
        candidates = []
        for variant in plan.get('alternates',{}).get(name,[name]):
            source = sources[variant]
            hits, _ = attacks(source)
            for hit in hits:
                if hit < .014 or hit + length > len(source)/RATE or ((name,hit) in used and not plan.get("flip")):
                    continue
                matches = clashes = 0
                for beat in range(round(length * bpm / 60)):
                    pos = round((hit + beat * bar/4) * RATE)
                    pitch = dominant_note(source[pos:pos+9600])
                    pcs = chords[bar_id + beat//4]['pcs']
                    if pitch is None or not pcs:
                        clashes += 1
                    elif pitch%12 in pcs:
                        matches += 1
                    elif (pitch+1)%12 in pcs or (pitch-1)%12 in pcs:
                        clashes += 1
                candidates.append((clashes, abs(start-hit) if plan.get("flip") else -matches, abs(start-hit), variant, hit))
        variant = min(candidates)[-2]
        source = sources[variant]
        print(variant)
        attack = min(candidates)[-1]
        used.add((name,attack))
        print('source',round(float(attack),4))
        nearest = np.argmin(abs(times - bar_id * bar))
        anchor = times[nearest]
        if abs(anchor - bar_id * bar) > .07:
            print('unconfirmed anchor', bar_id, anchor)
            continue
        first = round((attack - .014) * RATE)
        clip = source[first:first + round(length * RATE)].copy()
        clip[:480] *= np.linspace(0,1,480)[:,None]
        clip[-7200:] *= np.linspace(1,0,7200)[:,None]
        # Phrase accents and releases, applied to the recording before transcription.
        accents = [2,-9,-2,-12,1,-7,-1,-11]
        seconds = np.arange(len(clip))/RATE
        envelope = np.interp(seconds, np.arange(8)*bar/4+.075, accents)
        clip *= (10**(envelope/20))[:,None]
        index = round((anchor - .014) * RATE)
        layer = np.zeros_like(bed)
        layer[index:index+len(clip)] = clip
        local, _ = attacks(layer[index-2400:index+24000])
        delay = float((local[0] + (index-2400)/RATE - anchor)*1000)
        phrase_notes = []
        for beat in range(round(length * bpm / 60)):
            pos = round((anchor + beat * bar / 4) * RATE)
            pitch = dominant_note(layer[pos:pos+9600])
            if pitch is not None:
                phrase_notes.append(dict(step=bar_id*16+beat*4,pitch=pitch,duration_steps=1,
                    velocity=int(np.clip(100+20*np.log10(np.std(layer[pos:pos+9600])+1e-8),1,127))))
        print(name,bar_id,round(anchor+offset,4),round(delay,2),[n['pitch']%12 for n in phrase_notes])
        notes.extend(phrase_notes)
        alignment.append(delay)
        layers.append(layer)
    # Audio transcription for harmonic checking only. No MIDI performance.
    score=dict(bars=16,bpm=bpm,midi_tracks=[dict(name='Guitar transcription',preset='sfz_piano',notes=notes)],
               tracks={'Backing':dict(gain_db=0,automation=[dict(param='gain_db',to_bar=8,from_val=0,to_val=-10)])})
    report=soul.verify_soul_composition(score,dossier,instrument_ranges=INSTRUMENT_RANGES)
    print(report['metrics'],report['track_stats'])
    for name,data in [('dossier',dossier),('analysis',score),('verification',report)]:
        (output / (name+'.json')).write_text(json.dumps(data,indent=2))
    if plan.get('analyze_only',False):
        return
    if not report['passed'] or not notes or len(layers)!=len(plan['phrases']) or max(map(abs,alignment))>=20:
        raise ValueError('Review the measured phrase report before printing')
    finish(output,bed,layers,bar,alignment,plan.get('crescendo', False), plan.get('flip',False))

def finish(output, bed, layers, bar, alignment, crescendo, flip):
    t = np.arange(len(bed))/RATE
    width = np.interp(t/bar,[0,7,8,14],[.38,.45,1,1.12])
    side = signal.sosfiltfilt(signal.butter(4,185,fs=RATE,btype="highpass",output="sos"),
                              (bed[:,0]-bed[:,1])/2)*width
    mid = bed.mean(axis=1)
    mix = np.column_stack((mid+side,mid-side))
    gain = np.interp(t/bar,[0,6.8,7.2,7.9,8,12,14,16],[.67,.83,.28,.26,.95,1,1.08,1])
    mix *= gain[:,None]
    for layer in layers:
        if flip:
            # Carry the acoustic pick attack into the electric tone progressively.
            front = np.clip((t/bar-3)/5,0,1)
            drive = 1+front*3
            color = np.tanh(layer*drive[:,None])/drive[:,None]
            layer = signal.sosfiltfilt(signal.butter(2,4900,fs=RATE,output="sos"),color,axis=0)
        added = overdub_lead_on_intact_master(mix,layer,sr=RATE,target_rel_db=-1,early_room_mix=.045)-mix
        if flip:
            added *= np.interp(t/bar,[0,3,4,6,8,10,12,14],[.22,.35,.45,.65,.68,.5,.82,.9])[:,None]
            tap = round(bar*RATE*.375)
            added[tap:] += added[:-tap].copy()*.23
        mix += added
    if crescendo:
        # Open the tone gradually, keeping the low strings audible from the start.
        dark = signal.sosfiltfilt(signal.butter(2, 1750, fs=RATE, output='sos'), mix, axis=0)
        opening = np.interp(t/bar,[0,1,4,7],[.12,.32,.7,1])
        mix = dark + (mix-dark)*opening[:,None]
        # Swell into the downbeat from the actual electric phrase, with a short breath.
        end = round(8*bar*RATE)
        length = round(1.35*bar*RATE)
        if flip:
            # Recall the last acoustic pickup twice, tightening to a half-bar.
            size = round(bar*RATE)
            phrase = mix[end-2*size:end-size].copy()
            phrase[:1200] *= np.linspace(0,1,1200)[:,None]
            phrase[-1200:] *= np.linspace(1,0,1200)[:,None]
            swell = np.zeros((length,2))
            swell[-size:] = phrase
            half = size//2
            swell[-half:] *= np.linspace(1,0,half)[:,None]
            swell[-half:] += phrase[:half]*.7
        else:
            swell = layers[1][end:end+length][::-1].copy()
        swell = signal.sosfiltfilt(signal.butter(2, 1750, fs=RATE, output='sos'), swell, axis=0)
        curve = np.interp(np.linspace(0,1,length),[0,.32,.69,.83,.9,1],[0,.38,.85,1,0,0])
        swell *= (.032 if flip else .055) / max(1e-6,np.std(swell))
        mix[end-length:end] += swell*curve[:,None]
        # Preserve attack timing while easing the electric entry.
        rise = np.interp(t/bar,[0,.05,.6,2,5,6.6,7.5,8,8.6,10,11.8,12.5,14,15,16],
                         [0,.24,.62,.88,1.08,1.21,1,.39,.55,.64,.55,.88,1.14,1.15,.96])
        mix *= rise[:,None]
        mix[:end] *= 1.18
    difference = (mix[:,0]-mix[:,1])/2
    adjust = np.interp(t/bar,[0,7,8,14],[-.32,-.25,.06,.16])
    if crescendo:
        adjust += np.interp(t/bar,[0,7,8,11,13,14,16],[0,0,-.28,-.15,.09,.27,.1])
    mix[:,0] += difference*adjust
    mix[:,1] -= difference*adjust
    # Let the recorded last hit ring under the original decay.
    delay = round(bar/8*RATE)
    last = mix[round(15.5*bar*RATE):round(16*bar*RATE)].copy()
    last *= np.hanning(len(last))[:,None]
    for i in range(1,7):
        pos = round(15.5*bar*RATE)+i*delay
        mix[pos:pos+len(last)] += last*(.48**i)
    mix[-RATE:] *= np.linspace(1,0,RATE)[:,None]
    sf.write(output/'mix.wav',mix,RATE,subtype='FLOAT')
    print_master(output, bar, alignment)

def arrange_phrases(folder,plan):
    bar=plan['bar_seconds']
    output=folder
    length=round((16*bar+1.1)*RATE)
    lanes={}
    paths={}
    times=np.arange(length)/RATE
    breaker = hit_critic.CircuitBreaker()
    for role,source in plan['sources'].items():
        stem,shift=source
        dest=folder/(role+'-source.wav')
        if not dest.exists():
            subprocess.run(['ffmpeg','-v','error','-n','-i',folder.parents[2]/'stems'/stem,'-af',
                f'rubberband=pitch={2**(shift/12)}','-ar',str(RATE),'-c:a','pcm_f32le',dest],check=True)
        audio=read(dest)
        lane=np.zeros((length,2))
        for name,start,at,span,level in plan['clips']:
            if name!=role:
                continue
            count=round(span*bar*RATE)
            clip=audio[round(start*RATE):round(start*RATE)+count].copy()
            clip*=10**(level/20)/max(.0001,np.std(clip))
            fade=int(RATE*(.28 if role=='Choir' else .095))
            clip[-fade:]*=np.linspace(1,0,fade)[:,None]
            clip[:480]*=np.linspace(0,1,480)[:,None]
            first=round(at*bar*RATE)
            lane[first:first+count]+=clip
        if role in ('Choir','Guitar','Horns'):
            lane=signal.sosfiltfilt(signal.butter(2,146,fs=RATE,btype='highpass',output='sos'),lane,axis=0)
        if 'arcs' in plan and role in plan['arcs']:
            points=np.array(plan['arcs'][role])
            lane*=np.interp(times/bar,points[:,0],points[:,1])[:,None]
        lanes[role]=lane
        paths[role]=folder/(role+'.wav')
        sf.write(paths[role],lane,RATE,subtype='FLOAT')
    dossier=soul.build_soul_dossier(repo_root=Path.cwd(),theory=dict(bars=16,chorus_bar=12),stem_wavs=paths,
          bpm=240/bar,vocal_rule='Isolated Mozart choir only',ripped_vocals_only=True)
    (folder/'dossier.json').write_text(json.dumps(dossier,indent=2))
    if plan.get('optimize'):
        optimize(folder,bar,lanes,dossier)
        return
    if plan.get('search'):
        guitar = read(folder/'Guitar-source.wav')
        times, weights = attacks(guitar[:RATE*32])
        choir = lanes['Choir']
        pcs = dossier['stem_harmonic_maps']['Choir']['bars'][14]['pcs']
        print('target',pcs)
        candidates=[]
        for start in times:
            pitches=[dominant_note(guitar[round((start+b*bar/4)*RATE):round((start+b*bar/4)*RATE)+9600]) for b in range(4)]
            if None in pitches:continue
            clashes=sum(any((p-k)%12 in (1,11) for k in pcs) and p%12 not in pcs for p in pitches)
            candidates.append((clashes,-sum(p%12 in pcs for p in pitches),float(start),[p%12 for p in pitches]))
        print(sorted(candidates)[:5])
        return
    reports=[]
    for role,other in [('Guitar','Choir'),('Choir','Guitar')]:
        notes=[]
        for beat in range(64):
            pos=round(beat*bar*RATE/4)
            clip=lanes[role][pos:pos+9600]
            if min(np.std(clip),np.std(lanes[other][pos:pos+9600]))<.006:
                continue
            pitch=dominant_note(clip)
            if pitch:
                notes.append(dict(pitch=pitch,step=beat*4,duration_steps=1,velocity=int(np.clip(100+20*np.log10(np.std(clip)),1,127))))
        if notes:
            check=dict(dossier,stem_harmonic_maps={other:dossier['stem_harmonic_maps'][other]})
            score=dict(midi_tracks=[dict(name=role,preset='sfz_piano',notes=notes)],bars=16,tracks={
                k: {"automation": [dict(param="gain_db",from_bar=a,to_bar=b,
                    from_val=20*np.log10(max(x,1e-9)),to_val=20*np.log10(max(y,1e-9)))
                    for (a,x),(b,y) in zip(points,points[1:])]}
                for k,points in plan.get("arcs",{}).items() if k in lanes})
            result=soul.verify_soul_composition(score,check,instrument_ranges=INSTRUMENT_RANGES)
            print(role,result['metrics']['strong_beat_clashes'],result['metrics']['strong_beat_checked'],result['violations'][:2])
            if not result["passed"] and not result["metrics"]["strong_beat_clashes"]:
                breaker.strike("verification", "transcription")
            reports.append(result)
    (folder/'checks.json').write_text(json.dumps(reports,indent=2))
    if not reports or any(not r["metrics"]["strong_beat_checked"] for r in reports):
        raise ValueError("missing transcription checks")
    # Shape the shared midrange when the voices crest.
    if plan.get('arcs'):
        voices = lanes['Choir'].mean(axis=1)
        envelope = signal.sosfiltfilt(signal.butter(2, 7, fs=RATE, output='sos'), abs(voices))
        depth = np.clip(envelope / max(np.percentile(envelope,95),1e-6),0,1)
        pocket = signal.butter(2,[1200,2600],fs=RATE,btype='bandpass',output='sos')
        for part in ('Guitar','Horns'):
            center = signal.sosfiltfilt(pocket,lanes[part].mean(axis=1))
            lanes[part] -= ((1-10**(-1.8/20))*depth*center)[:,None]
    mix=sum(lanes.values())
    for role in ('Guitar','Horns'):
        for ms,gain in [(19,.11),(39,.07)]:
            lag=round(ms*RATE/1000)
            mix[lag:]+=lanes[role][:-lag,::-1]*gain
    for lag in range(1,6):
        delay=round(lag*bar*RATE/6)
        mix[delay:]+=lanes['Choir'][:-delay,::-1]*(.32**lag)
    mid=mix.mean(axis=1)
    side=signal.sosfiltfilt(signal.butter(4,180,fs=RATE,btype='highpass',output='sos'),(mix[:,0]-mix[:,1])/2)
    side*=np.interp(times/bar,[0,3,4,10,12,15],[.32,.4,.85,.7,1.24,1.4])
    mix=np.column_stack((mid+side,mid-side))
    mix[-RATE:]*=np.linspace(1,0,RATE)[:,None]
    sf.write(output/'mix.wav',mix,RATE,subtype='FLOAT')
    print_master(output, bar, arcs=plan.get("arcs"), reports=reports)


def run(path, *, director_plan=False):
    if director_plan:
        from lyra_v6_tools import run_director_plan
        from colab_ace_client import remote_gpu_permission
        with remote_gpu_permission(allow_remote_gpu=False):
            return run_director_plan(path)
    path = Path(path)
    plan = json.loads(path.read_text(encoding="utf-8-sig"))
    path = path.resolve()
    folder = Path(__file__).resolve().parents[1] / "exports" / "runs" / uuid.uuid4().hex
    folder.mkdir(parents=True)
    if 'clips' in plan:
        for role in plan['sources']:
            if not role.isalnum():
                raise ValueError("invalid role")
            src = path.parent / (role+"-source.wav")
            if src.exists():
                shutil.copyfile(src, folder/src.name)
        return arrange_phrases(folder, plan)
    if "inspect" in plan:
        return inspect(path.parent, plan["inspect"])
    plan["backing"] = str((path.parent / plan["backing"]).resolve())
    revise(folder, plan)



def optimize(folder,bar,lanes,dossier):
    guitar=read(folder/'Guitar-source.wav')
    choir=lanes['Choir']
    hits,_=attacks(guitar[:RATE*32])
    for first,span in [(1,1),(4,2),(8,2),(12,2),(14,2)]:
        options=[]
        for onset in hits:
            if not 12<onset<24:continue
            score=0
            for beat in range(span*4):
                start=round((first+beat/4)*bar*RATE)
                if np.std(choir[start:start+9600])<.006:continue
                pos=round((onset+beat*bar/4)*RATE)
                note=dominant_note(guitar[pos:pos+9600])
                if note is None:continue
                pcs=dossier['stem_harmonic_maps']['Choir']['bars'][first+beat//4]['pcs']
                score+= 2 if note%12 in pcs else -5 if any((note-p)%12 in [1,11] for p in pcs) else 0
            options.append((score,float(onset)))
        print(first,sorted(options,reverse=True)[:5])
