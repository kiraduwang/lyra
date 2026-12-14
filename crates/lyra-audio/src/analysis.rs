use anyhow::{Result, ensure};
use rayon::prelude::*;
use std::{
    collections::HashMap,
    path::Path,
    sync::{Arc, Mutex, OnceLock},
};
use symphonia::core::{
    audio::{SampleBuffer, SignalSpec},
    errors::Error,
    io::MediaSourceStream,
    probe::Hint,
};
pub type Bars = Arc<[[f32; 2]]>;
type Cache = Mutex<HashMap<blake3::Hash, Bars>>;
static CACHE: OnceLock<Cache> = OnceLock::new();
pub fn buckets(x: &[[f32; 2]]) -> Bars {
    x.par_chunks(x.len().div_ceil(1024).max(1))
        .map(|part| {
            part.iter()
                .flatten()
                .fold([0f32; 2], |[a, b], &v| [a.min(v), b.max(v)])
        })
        .collect::<Vec<_>>()
        .into()
}
pub fn cached(path: &Path) -> Result<Bars> {
    let key = blake3::Hasher::new()
        .update_reader(std::fs::File::open(path)?)?
        .finalize();
    let cache = CACHE.get_or_init(Default::default);
    if let Some(v) = cache.lock().unwrap_or_else(|e| e.into_inner()).get(&key) {
        return Ok(v.clone());
    }
    let src = MediaSourceStream::new(Box::new(std::fs::File::open(path)?), Default::default());
    let mut f = symphonia::default::get_probe()
        .format(
            Hint::new().with_extension("wav"),
            src,
            &Default::default(),
            &Default::default(),
        )?
        .format;
    let track = f
        .default_track()
        .ok_or_else(|| anyhow::anyhow!("Missing WAV track"))?;
    let mut d = symphonia::default::get_codecs().make(&track.codec_params, &Default::default())?;
    let mut frames = Vec::new();
    loop {
        let packet = match f.next_packet() {
            Ok(p) => p,
            Err(Error::IoError(e)) if e.kind() == std::io::ErrorKind::UnexpectedEof => break,
            Err(e) => return Err(e.into()),
        };
        let decoded = d.decode(&packet)?;
        let spec: SignalSpec = *decoded.spec();
        let mut samples = SampleBuffer::<f32>::new(decoded.capacity() as u64, spec);
        samples.copy_interleaved_ref(decoded);
        frames.extend(
            samples
                .samples()
                .chunks_exact(spec.channels.count())
                .map(|p| [p[0], *p.last().unwrap_or(&p[0])]),
        );
    }
    ensure!(!frames.is_empty(), "Empty file");
    let bars = buckets(&frames);
    let mut c = cache.lock().unwrap_or_else(|e| e.into_inner());
    if c.len() >= 256 {
        c.clear()
    }
    c.insert(key, bars.clone());
    Ok(bars)
}
pub fn sum(data: &[Vec<[f32; 2]>]) -> Vec<[f32; 2]> {
    let mut mix = vec![[0.; 2]; data.iter().map(Vec::len).max().unwrap_or(0)];
    for track in data {
        for (dst, src) in mix.iter_mut().zip(track) {
            dst[0] += src[0];
            dst[1] += src[1];
        }
    }
    mix
}
