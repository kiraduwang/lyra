//! Native Rust bridge to the unified Lyra V8 Python DSP & Recomposition pipeline (0 CU).
//!
//! Eliminates REAPER friction for daily ideation:
//! - Spawns `workers/stem-separator/lyra_v8_pipeline.py` using `LYRA_PYTHON`
//! - Loads typed 6-axis Hit Verifier scores, Section Macro-Dynamic Arcs, and the
//!   instant 48 kHz acoustic preview WAV directly into native Rust (`WasapiWavPlayer`)
//! - Enforces atomic `hook_approved_by_human` updates on `session_graph.json`.

use anyhow::{Context, Result, bail};
use serde::{Deserialize, Serialize};
use serde_json::Value;
use std::fs;
use std::path::{Path, PathBuf};
use std::process::Command;

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct V8RunRequest {
    pub reference_wav: PathBuf,
    pub out_dir: PathBuf,
    pub title: String,
    pub preset_id: String,
    pub target_key: Option<String>,
    pub target_meter: Option<String>,
    pub target_bpm: Option<f64>,
    pub composer: Option<String>,
    pub max_preview_sec: Option<f64>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct V8SectionArc {
    pub label: String,
    pub start_bar: u32,
    pub end_bar: u32,
    pub target_gain_db: f64,
    pub target_density: f64,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct V8RunSummary {
    pub run_id: String,
    pub run_dir: PathBuf,
    pub title: String,
    pub preset_id: String,
    pub elapsed_sec: f64,
    pub overall_score: f64,
    pub passed: bool,
    pub audio_passed: Option<bool>,
    pub macro_lift_db: f64,
    pub inter_role_pocket_ms: f64,
    pub hook_approved_by_human: bool,
    pub preview_wav: Option<PathBuf>,
    pub mastered_wav: Option<PathBuf>,
    pub lyria_interaction_id: Option<String>,
    pub previous_interaction_id: Option<String>,
    pub axis_scores: Vec<(String, f64)>,
    pub duration_sec: Option<f64>,
    pub rms_dbfs: Option<f64>,
    pub peak_dbfs: Option<f64>,
    pub crest_db: Option<f64>,
    pub side_mid: Option<f64>,
    pub low_mono_corr: Option<f64>,
    pub sections: Vec<V8SectionArc>,
    pub hard_failures: Vec<String>,
}

const ALLOWED_DOTENV_KEYS: [&str; 13] = [
    "LYRA_MODELS",
    "LYRA_STABLE_AUDIO_URL",
    "LYRA_STABLE_AUDIO_TOKEN",
    "STABILITY_API_KEY",
    "GEMINI_API_KEY",
    "LYRA_PYTHON",
    "LYRA_ACE_URL",
    "LYRA_ACE_TOKEN",
    "LYRA_REAPER_EXE",
    "LYRA_ENV",
    "LYRA_ASTRA_MODEL",
    "LYRA_GCP_REGION",
    "LYRA_CLOUD_RUN_PROXY_ADDR",
];

/// Read strictly allowlisted keys from `<repo_root>/.env` (never mutates process env,
/// never logs values, and rejects non-allowlisted keys such as `PATH` or `LD_PRELOAD`).
pub fn parse_local_dotenv(repo_root: &Path) -> Vec<(String, String)> {
    let Ok(raw) = fs::read_to_string(repo_root.join(".env")) else {
        return Vec::new();
    };
    let mut out = Vec::new();
    for line in raw.lines() {
        let trimmed = line.trim();
        if trimmed.is_empty() || trimmed.starts_with('#') {
            continue;
        }
        let Some((k, v)) = trimmed.split_once('=') else {
            continue;
        };
        let key = k.trim();
        if !ALLOWED_DOTENV_KEYS.contains(&key) {
            continue;
        }
        let val = v.trim();
        let val = if (val.starts_with('"') && val.ends_with('"') && val.len() >= 2)
            || (val.starts_with('\'') && val.ends_with('\'') && val.len() >= 2)
        {
            &val[1..val.len() - 1]
        } else {
            val
        };
        if !val.is_empty() && !val.starts_with("<your-") {
            out.push((key.to_string(), val.to_string()));
        }
    }
    out
}

fn dotenv_var(repo_root: &Path, key: &str) -> Option<String> {
    if let Ok(v) = std::env::var(key)
        && !v.trim().is_empty()
    {
        return Some(v);
    }
    parse_local_dotenv(repo_root)
        .into_iter()
        .find(|(k, _)| k == key)
        .map(|(_, v)| v)
}

fn apply_lyra_env(cmd: &mut Command, repo_root: &Path) {
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        cmd.creation_flags(0x08000000);
    }
    for (k, v) in parse_local_dotenv(repo_root) {
        if std::env::var_os(&k).is_none() {
            cmd.env(k, v);
        }
    }
}

/// Resolve the configured Python executable (checks `LYRA_PYTHON` in env or local `.env`, then `.venv`).
pub fn resolve_lyra_python_for(repo_root: &Path) -> Result<PathBuf> {
    if let Some(raw) = dotenv_var(repo_root, "LYRA_PYTHON") {
        let p = PathBuf::from(raw.trim());
        if p.is_file() {
            return Ok(p);
        }
    }
    let local_venv = repo_root.join(".venv").join("Scripts").join("python.exe");
    if local_venv.is_file() {
        return Ok(local_venv);
    }
    bail!(
        "Set LYRA_PYTHON in your environment or local .env (or create .venv) before running the V8 pipeline"
    )
}

/// Resolve the configured Python executable (prefers `LYRA_PYTHON`, never falls back to bare system Python).
pub fn resolve_lyra_python() -> Result<PathBuf> {
    if let Ok(raw) = std::env::var("LYRA_PYTHON") {
        let p = PathBuf::from(raw.trim());
        if p.is_file() {
            return Ok(p);
        }
    }
    bail!(
        "Set LYRA_PYTHON to the existing splitter venv python executable before running V8 pipeline"
    )
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct DecodedNote {
    #[serde(default)]
    pub role: String,
    pub pitch: u8,
    pub start_sec: f32,
    pub end_sec: f32,
    pub velocity: u8,
}

fn decoded_notes(value: &Value) -> Vec<DecodedNote> {
    const LIMIT: usize = 2_000;
    let mut groups: Vec<_> = value
        .as_object()
        .into_iter()
        .flatten()
        .map(|(role, notes)| (Some(role), notes))
        .chain(std::iter::once((None, value)))
        .filter_map(|(role, notes)| Some((role, notes.as_array()?.as_slice())))
        .filter(|(_, notes)| !notes.is_empty())
        .collect();
    // Give sparse stems their full share first, then distribute the remaining
    // slots evenly across denser stems and across each stem's timeline.
    groups.sort_by_key(|(_, notes)| notes.len());
    let mut result = Vec::new();
    for (i, &(role, notes)) in groups.iter().enumerate() {
        let count = notes.len().min((LIMIT - result.len()) / (groups.len() - i));
        for j in 0..count {
            let index = j * (notes.len() - 1) / count.saturating_sub(1).max(1);
            let Ok(mut note) = DecodedNote::deserialize(&notes[index]) else {
                continue;
            };
            if let Some(role) = role {
                note.role.clone_from(role);
            }
            if !note.role.is_empty()
                && note.pitch <= 127
                && note.velocity <= 127
                && note.start_sec >= 0.
                && note.end_sec.is_finite()
                && note.end_sec > note.start_sec
            {
                result.push(note);
            }
        }
    }
    result
}

fn spectral_tilt(value: &Value) -> Option<[f32; 3]> {
    let bands = if value.is_object() {
        ["low", "mid", "high"].map(|key| &value[key])
    } else {
        let [low, mid, high] = value.as_array()?.as_slice() else {
            return None;
        };
        [low, mid, high]
    };
    let [Some(low), Some(mid), Some(high)] =
        bands.map(|v| v.as_f64().map(|n| n as f32).filter(|n| n.is_finite()))
    else {
        return None;
    };
    Some([low, mid, high])
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct V8DecodeSummary {
    pub out_dir: PathBuf,
    pub bpm: f64,
    pub meter: String,
    pub key: String,
    pub separation_mode: String,
    pub midi_path: PathBuf,
    pub stems: Vec<(String, PathBuf)>,
    pub bar_chords: Vec<String>,
    #[serde(default)]
    pub notes: Vec<DecodedNote>,
    #[serde(default)]
    pub spectral_tilt: Option<[f32; 3]>,
    pub prompt_tags: Vec<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct V8StableAudioRequest {
    pub guide_audio: Option<PathBuf>,
    pub out_dir: PathBuf,
    pub title: String,
    pub mode: String,
    pub prompt: String,
    pub init_noise_level: f64,
    pub seconds_total: f64,
}

fn pipeline(repo: &Path) -> Result<Command> {
    let mut cmd = Command::new(resolve_lyra_python_for(repo)?);
    apply_lyra_env(&mut cmd, repo);
    cmd.current_dir(repo)
        .arg("workers/stem-separator/lyra_v8_pipeline.py");
    Ok(cmd)
}

fn decode_summary(out: &Path) -> Result<V8DecodeSummary> {
    let v: Value = serde_json::from_slice(&fs::read(out.join("decoded_notes.json"))?)?;
    let mode = v["separation_mode"]
        .as_str()
        .context("Missing separation mode")?;
    let roles: &[&str] = match mode {
        "mix_fallback" => &["Mix"],
        "htdemucs_6s" => &["Vocals", "Guitar", "Bass", "Drums", "Piano", "Other"],
        _ => bail!("Unknown separation mode"),
    };
    let mut stems = Vec::new();
    for &role in roles {
        let path = PathBuf::from(v["stems"][role].as_str().context("Missing stem")?);
        if !path.is_file() {
            bail!("Missing {role} WAV");
        }
        stems.push((role.to_string(), path));
    }
    Ok(V8DecodeSummary {
        out_dir: out.into(),
        stems,
        separation_mode: mode.into(),
        bpm: v["bpm"].as_f64().context("Missing BPM")?,
        key: serde_json::from_value(v["key"].clone())?,
        meter: serde_json::from_value(v["meter"].clone())?,
        midi_path: serde_json::from_value(v["midi_path"].clone())?,
        bar_chords: serde_json::from_value(v["bar_chords"].clone())?,
        notes: decoded_notes(&v["notes"]),
        spectral_tilt: spectral_tilt(&v["sound_signature"]["master"]["spectral_tilt"]),
        prompt_tags: serde_json::from_value(v["sound_signature"]["master"]["prompt_tags"].clone())
            .unwrap_or_default(),
    })
}

pub fn decode_song_offline(
    repo_root: &Path,
    audio_path: &Path,
    out_dir: &Path,
) -> Result<V8DecodeSummary> {
    if !audio_path.is_file() {
        bail!("Missing reference audio");
    }
    let output = pipeline(repo_root)?
        .arg("--decode")
        .arg(audio_path)
        .arg("--out-dir")
        .arg(out_dir)
        .output()?;
    if !output.status.success() {
        bail!("Local decode failed. Check audio and splitter environment.");
    }
    decode_summary(out_dir)
}

pub fn run_master_match_offline(
    repo_root: &Path,
    run_dir: &Path,
    decoded_notes: Option<&Path>,
) -> Result<V8RunSummary> {
    let mut cmd = pipeline(repo_root)?;
    cmd.arg("--master-match").arg(run_dir);
    if let Some(notes) = decoded_notes {
        cmd.arg("--decoded-notes").arg(notes);
    }
    if !cmd.output()?.status.success() {
        bail!("Local master match failed. Check the preview WAV and reference notes.");
    }
    let summary = load_v8_run_summary(run_dir)?;
    if summary.mastered_wav.is_none() {
        bail!("Master match did not produce a WAV.");
    }
    Ok(summary)
}

pub fn export_instrumental_bed_offline(repo_root: &Path, decoded_dir: &Path) -> Result<PathBuf> {
    let output = pipeline(repo_root)?
        .arg("--export-instrumental-bed")
        .arg(decoded_dir)
        .output()?;
    let wav = decoded_dir.join("instrumental_bed.wav");
    if !output.status.success() || !wav.is_file() {
        bail!("Instrumental bed export failed. Check the six separated stems.");
    }
    Ok(wav)
}

pub fn check_stable_audio_health(repo_root: &Path) -> Result<(bool, String)> {
    let output = pipeline(repo_root)?
        .arg("--check-stable-audio-health")
        .output()?;
    let value: Value = serde_json::from_slice(&output.stdout)?;
    let ok = output.status.success() && value["ok"] == true;
    Ok((
        ok,
        if ok {
            "Stable Audio online"
        } else {
            "Check Stable Audio notebook and configuration"
        }
        .into(),
    ))
}

pub fn run_stable_audio_approved(
    repo_root: &Path,
    req: &V8StableAudioRequest,
) -> Result<V8RunSummary> {
    let guide = req
        .guide_audio
        .as_ref()
        .filter(|p| p.is_file())
        .context("Stable Audio requires a guide")?;
    if !matches!(req.mode.as_str(), "colab_medium" | "api_large")
        || req.prompt.trim().is_empty()
        || !(0.0..=1.0).contains(&req.init_noise_level)
        || !(0.0 < req.seconds_total && req.seconds_total <= 360.0)
    {
        bail!("Invalid Stable Audio parameters");
    }
    if req.out_dir.join("run_manifest_v8.json").exists() {
        bail!("Run already exists");
    }
    let output = pipeline(repo_root)?
        .arg("--stable-audio")
        .arg("--stable-audio-mode")
        .arg(&req.mode)
        .arg("--guide-stem")
        .arg(guide)
        .arg("--out-dir")
        .arg(&req.out_dir)
        .arg("--title")
        .arg(&req.title)
        .arg("--prompt")
        .arg(&req.prompt)
        .arg("--init-noise-level")
        .arg(req.init_noise_level.to_string())
        .arg("--seconds-total")
        .arg(req.seconds_total.to_string())
        .output()?;
    if !output.status.success() && !req.out_dir.join("run_manifest_v8.json").is_file() {
        bail!("Stable Audio dispatch failed. Check credentials and guide.");
    }
    load_v8_run_summary(&req.out_dir)
}

pub fn record_v8_approval(repo: &Path, dir: &Path) -> Result<()> {
    pipeline(repo)?.arg("--record-approval").arg(dir).output()?;
    Ok(())
}

#[derive(Debug, Deserialize)]
pub struct LyriaStemEditSuggestion {
    pub weakest_role: String,
    pub diagnosis: String,
    pub edit_prompt: String,
}

fn pipeline_json<T: serde::de::DeserializeOwned>(cmd: &mut Command) -> Result<T> {
    let output = cmd.output().context("Running offline Lyra pipeline")?;
    if !output.status.success() {
        bail!(
            "Offline pipeline failed ({}): {}",
            output.status,
            String::from_utf8_lossy(&output.stderr).trim()
        );
    }
    serde_json::from_slice(&output.stdout).context("Invalid offline pipeline response")
}

pub fn record_v8_rejection(repo_root: &Path, run_dir: &Path, reason: &str) -> Result<bool> {
    #[derive(Deserialize)]
    struct Rejection {
        recorded: bool,
    }
    let mut cmd = pipeline(repo_root)?;
    cmd.arg("--record-rejection")
        .arg(run_dir)
        .arg("--reason")
        .arg(reason);
    Ok(pipeline_json::<Rejection>(&mut cmd)?.recorded)
}

pub fn suggest_lyria_stem_edit_offline(
    repo_root: &Path,
    decoded_dir: &Path,
    goal: &str,
) -> Result<LyriaStemEditSuggestion> {
    let mut cmd = pipeline(repo_root)?;
    cmd.arg("--lyria-stem-edit").arg(decoded_dir);
    if !goal.trim().is_empty() {
        cmd.arg("--prompt").arg(goal);
    }
    pipeline_json(&mut cmd)
}

/// Execute the unified offline Lyra V8 pipeline (0 CU) and return a typed native summary.
pub fn run_v8_pipeline_offline(repo_root: &Path, req: &V8RunRequest) -> Result<V8RunSummary> {
    if !matches!(req.composer.as_deref(), None | Some("offline_v8")) {
        bail!("Remote listening requires explicit approval");
    }
    run_v8_composer_approved(repo_root, req, "", None)
}

pub fn run_v8_composer_approved(
    repo_root: &Path,
    req: &V8RunRequest,
    prompt: &str,
    decoded: Option<&Path>,
) -> Result<V8RunSummary> {
    let composer = req.composer.as_deref().unwrap_or("offline_v8");
    if !matches!(composer, "offline_v8" | "astra" | "gemini") {
        bail!("Unknown composer");
    }
    if !req.reference_wav.is_file() {
        bail!("Reference WAV not found: {}", req.reference_wav.display());
    }
    let py = resolve_lyra_python_for(repo_root)?;
    let script = repo_root
        .join("workers")
        .join("stem-separator")
        .join("lyra_v8_pipeline.py");
    if !script.is_file() {
        bail!("Missing V8 pipeline script: {}", script.display());
    }

    let mut cmd = Command::new(&py);
    apply_lyra_env(&mut cmd, repo_root);
    cmd.arg(&script)
        .arg("--reference")
        .arg(&req.reference_wav)
        .arg("--out-dir")
        .arg(&req.out_dir)
        .arg("--title")
        .arg(&req.title)
        .arg("--preset")
        .arg(&req.preset_id);

    cmd.arg("--composer")
        .arg(composer)
        .arg("--prompt")
        .arg(prompt);
    if let Some(path) = decoded {
        cmd.arg("--decoded-notes").arg(path);
    }
    if let Some(k) = &req.target_key
        && !k.trim().is_empty()
    {
        cmd.arg("--key").arg(k.trim());
    }
    if let Some(m) = &req.target_meter
        && !m.trim().is_empty()
    {
        cmd.arg("--meter").arg(m.trim());
    }
    if let Some(bpm) = req.target_bpm {
        cmd.arg("--bpm").arg(format!("{bpm:.3}"));
    }
    if let Some(sec) = req.max_preview_sec {
        cmd.arg("--max-preview-sec").arg(format!("{sec:.3}"));
    }

    let output = cmd
        .current_dir(repo_root)
        .output()
        .with_context(|| format!("Failed to launch {}", py.display()))?;
    if !output.status.success() {
        if composer != "offline_v8" {
            bail!("Remote composition failed. Check provider settings.");
        }
        let err = String::from_utf8_lossy(&output.stderr);
        bail!("Lyra V8 pipeline failed: {}", err.trim());
    }
    load_v8_run_summary(&req.out_dir)
}

/// Load a typed `V8RunSummary` from any V8 run folder (reads live approval from `session_graph.json`).
pub fn load_v8_run_summary(run_dir: &Path) -> Result<V8RunSummary> {
    let manifest_path = run_dir.join("run_manifest_v8.json");
    let raw = fs::read_to_string(&manifest_path)
        .with_context(|| format!("Failed to read {}", manifest_path.display()))?;
    let m: Value = serde_json::from_str(&raw)?;
    let ver = &m["verification"];

    // Read authoritative live human-approval state from session_graph.json
    let sg_path = run_dir.join("session_graph.json");
    let hook_approved = fs::read_to_string(&sg_path)
        .ok()
        .and_then(|s| serde_json::from_str::<Value>(&s).ok())
        .and_then(|v| v["hook_approved_by_human"].as_bool())
        .unwrap_or_else(|| m["hook_approved_by_human"].as_bool().unwrap_or(false));

    let metrics = &ver["audio_metrics"];
    let mut axis_scores = Vec::new();
    if let Some(obj) = ver["axis_scores"].as_object() {
        for (k, v) in obj {
            if let Some(score) = v.as_f64() {
                axis_scores.push((k.clone(), score));
            }
        }
        axis_scores.sort_by(|a, b| a.0.cmp(&b.0));
    }

    let hard_failures = ver["hard_failures"]
        .as_array()
        .map(|arr| {
            arr.iter()
                .filter_map(|v| v.as_str().map(String::from))
                .collect()
        })
        .unwrap_or_default();

    let mut sections = Vec::new();
    let recomp_path = run_dir.join("recomposition_v8.json");
    if let Ok(r_raw) = fs::read_to_string(&recomp_path)
        && let Ok(r_val) = serde_json::from_str::<Value>(&r_raw)
        && let Some(arr) = r_val["sections"].as_array()
    {
        for s in arr {
            sections.push(V8SectionArc {
                label: s["label"].as_str().unwrap_or("Section").to_string(),
                start_bar: s["start_bar"].as_u64().unwrap_or(0) as u32,
                end_bar: s["end_bar"].as_u64().unwrap_or(0) as u32,
                target_gain_db: s["target_gain_db"].as_f64().unwrap_or(0.0),
                target_density: s["target_density"].as_f64().unwrap_or(0.5),
            });
        }
    }

    let artifact = |name: &str| {
        m["artifacts"][name]
            .as_str()
            .map(|rel| run_dir.join(rel))
            .filter(|p| p.is_file())
    };

    let run_id = run_dir
        .file_name()
        .and_then(|n| n.to_str())
        .unwrap_or("v8_run")
        .to_string();

    Ok(V8RunSummary {
        run_id,
        run_dir: run_dir.to_path_buf(),
        title: m["title"].as_str().unwrap_or("Lyra V8").to_string(),
        preset_id: m["preset_id"]
            .as_str()
            .unwrap_or("opera_belico")
            .to_string(),
        elapsed_sec: m["elapsed_sec"].as_f64().unwrap_or(0.0),
        overall_score: ver["overall_score"].as_f64().unwrap_or(0.0),
        passed: ver["passed"].as_bool().unwrap_or(false),
        audio_passed: ver["audio_passed"].as_bool(),
        macro_lift_db: ver["macro_lift_db"].as_f64().unwrap_or(0.0),
        inter_role_pocket_ms: ver["inter_role_pocket_ms"].as_f64().unwrap_or(0.0),
        hook_approved_by_human: hook_approved,
        preview_wav: artifact("preview_wav"),
        mastered_wav: artifact("mastered_wav"),
        lyria_interaction_id: m["lyria_interaction_id"]
            .as_str()
            .filter(|id| !id.trim().is_empty())
            .map(str::to_owned),
        previous_interaction_id: m["previous_interaction_id"].as_str().map(str::to_owned),
        axis_scores,
        duration_sec: metrics["duration_sec"].as_f64().filter(|v| *v > 0.),
        rms_dbfs: metrics["rms_dbfs"].as_f64(),
        peak_dbfs: metrics["peak_dbfs"].as_f64(),
        crest_db: metrics["crest_db"].as_f64(),
        side_mid: metrics["side_mid"].as_f64(),
        low_mono_corr: metrics["sound_signature"]["low_mono_corr"]
            .as_f64()
            .or_else(|| metrics["low_140hz_corr"].as_f64()),
        sections,
        hard_failures,
    })
}

/// Atomically flip `hook_approved_by_human = true` in `run_dir/session_graph.json`.
pub fn approve_v8_hook_atomic(run_dir: &Path) -> Result<()> {
    let sg_path = run_dir.join("session_graph.json");
    let raw =
        fs::read_to_string(&sg_path).with_context(|| format!("Missing {}", sg_path.display()))?;
    let mut val: Value = serde_json::from_str(&raw)?;
    let obj = val
        .as_object_mut()
        .context("session_graph.json must be a JSON object")?;
    obj.insert("hook_approved_by_human".to_string(), Value::Bool(true));

    let tmp_path = run_dir.join("session_graph.json.tmp");
    fs::write(&tmp_path, serde_json::to_string_pretty(&val)?)?;
    fs::rename(&tmp_path, &sg_path)?;
    Ok(())
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct V8ColabRequest {
    pub reference_audio: Option<PathBuf>,
    pub out_dir: PathBuf,
    pub title: String,
    pub task_type: String,
    pub prompt: String,
    pub strength: f64,
    pub target_meter: String,
    pub target_key: String,
    pub target_bpm: Option<f64>,
}

/// Check whether a configured Google Colab ACE-Step 1.5 XL server (`LYRA_ACE_URL`) is online (0 CU).
pub fn check_colab_health(repo_root: &Path) -> Result<(bool, String)> {
    let py = resolve_lyra_python_for(repo_root)?;
    let script = repo_root
        .join("workers")
        .join("stem-separator")
        .join("lyra_v8_pipeline.py");
    let mut cmd = Command::new(&py);
    apply_lyra_env(&mut cmd, repo_root);
    let output = cmd
        .arg(&script)
        .arg("--check-colab-health")
        .current_dir(repo_root)
        .output()
        .with_context(|| format!("Failed to launch {}", py.display()))?;
    let stdout = String::from_utf8_lossy(&output.stdout);
    if let Ok(val) = serde_json::from_str::<Value>(stdout.trim()) {
        let ok = val["ok"].as_bool().unwrap_or(false);
        let detail = if ok {
            "Colab online"
        } else {
            "Check ACE notebook and configuration"
        }
        .into();
        return Ok((ok, detail));
    }
    Ok((
        false,
        "Colab unreachable (set LYRA_ACE_URL in .env)".to_string(),
    ))
}

/// Execute an explicitly human-approved ACE-Step 1.5 XL job on the connected Google Colab server.
pub fn run_v8_colab_approved(repo_root: &Path, req: &V8ColabRequest) -> Result<V8RunSummary> {
    let py = resolve_lyra_python_for(repo_root)?;
    let script = repo_root
        .join("workers")
        .join("stem-separator")
        .join("lyra_v8_pipeline.py");
    let mut cmd = Command::new(&py);
    apply_lyra_env(&mut cmd, repo_root);
    cmd.arg(&script)
        .arg("--colab")
        .arg("--out-dir")
        .arg(&req.out_dir)
        .arg("--title")
        .arg(&req.title)
        .arg("--task")
        .arg(&req.task_type)
        .arg("--prompt")
        .arg(&req.prompt)
        .arg("--strength")
        .arg(format!("{:.2}", req.strength))
        .arg("--meter")
        .arg(&req.target_meter)
        .arg("--key")
        .arg(&req.target_key);
    if let Some(ref_p) = &req.reference_audio {
        cmd.arg("--reference").arg(ref_p);
    }
    if let Some(bpm) = req.target_bpm {
        cmd.arg("--bpm").arg(format!("{bpm:.2}"));
    }
    let output = cmd
        .current_dir(repo_root)
        .output()
        .with_context(|| format!("Failed to launch {}", py.display()))?;
    if !output.status.success() {
        bail!("Colab ACE-Step dispatch failed");
    }
    load_v8_run_summary(&req.out_dir)
}

/// Render an approved V8 run into real REAPER VST3 stems + editable `Lyra.rpp`.
pub fn render_v8_in_reaper(repo_root: &Path, run_dir: &Path) -> Result<PathBuf> {
    let py = resolve_lyra_python_for(repo_root)?;
    let script = repo_root
        .join("workers")
        .join("stem-separator")
        .join("lyra_v8_pipeline.py");
    let mut cmd = Command::new(&py);
    apply_lyra_env(&mut cmd, repo_root);
    let output = cmd
        .arg(&script)
        .arg("--render-reaper")
        .arg(run_dir)
        .current_dir(repo_root)
        .output()
        .with_context(|| format!("Failed to launch {}", py.display()))?;
    if !output.status.success() {
        let err = String::from_utf8_lossy(&output.stderr);
        bail!("REAPER stem render failed: {}", err.trim());
    }
    let stdout = String::from_utf8_lossy(&output.stdout);
    let val: Value =
        serde_json::from_str(stdout.trim()).context("Invalid JSON returned from REAPER render")?;
    Ok(val["rpp_path"]
        .as_str()
        .map(PathBuf::from)
        .unwrap_or_else(|| run_dir.join("reaper_stems").join("Lyra.rpp")))
}

/// Launch REAPER with the rendered `Lyra.rpp` project if installed locally.
pub fn open_in_reaper(repo_root: &Path, rpp_path: &Path) -> Result<()> {
    if !rpp_path.is_file() {
        bail!("REAPER project not found: {}", rpp_path.display());
    }
    let reaper = dotenv_var(repo_root, "LYRA_REAPER_EXE")
        .map(PathBuf::from)
        .filter(|p| p.is_file())
        .or_else(|| {
            [
                PathBuf::from(r"C:\Program Files\REAPER (x64)\reaper.exe"),
                PathBuf::from(r"C:\Program Files (x86)\REAPER\reaper.exe"),
            ]
            .into_iter()
            .find(|p| p.is_file())
        })
        .context("REAPER executable not found (set LYRA_REAPER_EXE in .env)")?;
    Command::new(reaper)
        .arg(rpp_path)
        .spawn()
        .context("Failed to launch REAPER")?;
    Ok(())
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct V8LyriaRequest {
    pub prompt: String,
    pub out_dir: PathBuf,
    pub title: String,
    pub reference: Option<PathBuf>,
    pub decoded_dir: Option<PathBuf>,
    pub previous_interaction_id: Option<String>,
    pub target_meter: String,
    pub target_key: String,
    pub target_bpm: Option<f64>,
}

pub struct V8LyriaBlueprintRequest<'a> {
    pub reference: Option<&'a Path>,
    pub decoded_dir: Option<&'a Path>,
    pub out_dir: &'a Path,
    pub prompt: &'a str,
    pub meter: &'a str,
    pub key: &'a str,
    pub bpm: Option<f64>,
}

/// Generate a 0-CU filter-safe timestamped Lyria 4 / Flow Music producer blueprint (`lyria4_blueprint.txt`).
pub fn generate_lyria_blueprint_offline(
    repo_root: &Path,
    req: &V8LyriaBlueprintRequest<'_>,
) -> Result<(PathBuf, String)> {
    let V8LyriaBlueprintRequest {
        reference,
        decoded_dir,
        out_dir,
        prompt,
        meter,
        key,
        bpm,
    } = *req;
    let py = resolve_lyra_python_for(repo_root)?;
    let script = repo_root
        .join("workers")
        .join("stem-separator")
        .join("lyra_v8_pipeline.py");
    let mut cmd = Command::new(&py);
    apply_lyra_env(&mut cmd, repo_root);
    cmd.arg(&script)
        .arg("--lyria-blueprint")
        .arg("--out-dir")
        .arg(out_dir)
        .arg("--prompt")
        .arg(prompt)
        .arg("--meter")
        .arg(meter)
        .arg("--key")
        .arg(key);
    if let Some(d) = decoded_dir {
        cmd.arg("--decoded-dir").arg(d);
    } else if let Some(r) = reference {
        cmd.arg("--reference").arg(r);
    }
    if let Some(b) = bpm {
        cmd.arg("--bpm").arg(format!("{b:.2}"));
    }
    let output = cmd
        .current_dir(repo_root)
        .output()
        .with_context(|| format!("Failed to launch {}", py.display()))?;
    if !output.status.success() {
        let err = String::from_utf8_lossy(&output.stderr);
        bail!("Lyria 4 blueprint failed: {}", err.trim());
    }
    let val: Value = serde_json::from_str(String::from_utf8_lossy(&output.stdout).trim())
        .context("Invalid JSON returned from --lyria-blueprint")?;
    let path = PathBuf::from(
        val["blueprint_path"]
            .as_str()
            .context("Missing blueprint_path")?,
    );
    let text = val["blueprint"]
        .as_str()
        .filter(|text| !text.trim().is_empty())
        .context("Missing blueprint text")?
        .to_string();
    Ok((path, text))
}

/// Dispatch an explicitly approved Lyria 4 API (`v1beta/interactions`, $0.10/call) generation or edit.
pub fn run_lyria_4_approved(repo_root: &Path, req: &V8LyriaRequest) -> Result<V8RunSummary> {
    let py = resolve_lyra_python_for(repo_root)?;
    let script = repo_root
        .join("workers")
        .join("stem-separator")
        .join("lyra_v8_pipeline.py");
    let mut cmd = Command::new(&py);
    apply_lyra_env(&mut cmd, repo_root);
    cmd.arg(&script)
        .arg("--lyria-4")
        .arg("--out-dir")
        .arg(&req.out_dir)
        .arg("--title")
        .arg(&req.title)
        .arg("--prompt")
        .arg(&req.prompt)
        .arg("--meter")
        .arg(&req.target_meter)
        .arg("--key")
        .arg(&req.target_key);
    if let Some(d) = &req.decoded_dir {
        cmd.arg("--decoded-dir").arg(d);
    } else if let Some(r) = &req.reference {
        cmd.arg("--reference").arg(r);
    }
    if let Some(prev) = &req.previous_interaction_id
        && !prev.trim().is_empty()
    {
        cmd.arg("--previous-interaction-id").arg(prev.trim());
    }
    if let Some(b) = req.target_bpm {
        cmd.arg("--bpm").arg(format!("{b:.2}"));
    }
    let output = cmd
        .current_dir(repo_root)
        .output()
        .with_context(|| format!("Failed to launch {}", py.display()))?;
    if !output.status.success() {
        let err = String::from_utf8_lossy(&output.stderr);
        bail!("Lyria 4 API dispatch failed: {}", err.trim());
    }
    load_v8_run_summary(&req.out_dir)
}

/// List local V8 runs sorted newest-first.
pub fn list_v8_runs(v8_runs_root: &Path) -> Vec<V8RunSummary> {
    let Ok(entries) = fs::read_dir(v8_runs_root) else {
        return Vec::new();
    };
    let mut dirs: Vec<PathBuf> = entries
        .filter_map(|e| e.ok().map(|x| x.path()))
        .filter(|p| p.is_dir() && p.join("run_manifest_v8.json").is_file())
        .collect();
    dirs.sort();
    dirs.reverse();
    dirs.into_iter()
        .take(20)
        .filter_map(|d| load_v8_run_summary(&d).ok())
        .collect()
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::time::{SystemTime, UNIX_EPOCH};

    fn make_temp_dir(tag: &str) -> PathBuf {
        let ns = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap()
            .as_nanos();
        let d = std::env::temp_dir().join(format!("lyra_v8_test_{tag}_{ns}"));
        fs::create_dir_all(&d).unwrap();
        d
    }

    #[test]
    fn decode_reads_stems_in_mixer_order_and_rejects_missing_tracks() {
        let dir = make_temp_dir("decode");
        let wav = dir.join("test.wav");
        fs::write(&wav, []).unwrap();
        let data = serde_json::json!({
            "bpm":95.0, "key":"Dm", "meter":"3/4", "separation_mode":"htdemucs_6s",
            "bar_chords":["Dm","A"], "midi_path":dir.join("Reconstruction.mid"),
            "stems":{"Bass":wav,"Guitar":wav,"Drums":wav,"Piano":wav,"Other":wav,"Vocals":wav},
            "sound_signature":{"master":{"prompt_tags":["bright"]}}
        });
        fs::write(dir.join("decoded_notes.json"), data.to_string()).unwrap();
        let study = decode_summary(&dir).unwrap();
        assert_eq!(study.stems[0].0, "Vocals");
        assert_eq!(study.stems.len(), 6);
        assert_eq!(study.prompt_tags, ["bright"]);
        assert_eq!(study.bar_chords, ["Dm", "A"]);
        assert!(study.notes.is_empty());
        assert_eq!(study.spectral_tilt, None);
        let mut data = data;
        let note = serde_json::json!({"pitch":60,"start_sec":0.5,"end_sec":1.25,"velocity":90});
        data["notes"] = serde_json::json!({"Piano":[null, note]});
        data["sound_signature"]["master"]["spectral_tilt"] =
            serde_json::json!({"low":0.2,"mid":0.5,"high":0.3});
        fs::write(dir.join("decoded_notes.json"), data.to_string()).unwrap();
        let parsed = decode_summary(&dir).unwrap();
        assert_eq!(parsed.spectral_tilt, Some([0.2, 0.5, 0.3]));
        assert_eq!(parsed.notes.len(), 1);
        let n = &parsed.notes[0];
        assert_eq!(
            (&*n.role, n.pitch, n.start_sec, n.end_sec, n.velocity),
            ("Piano", 60, 0.5, 1.25, 90)
        );
        let mut flat = note;
        flat["role"] = "Bass".into();
        assert_eq!(decoded_notes(&Value::Array(vec![flat; 2001])).len(), 2000);
        assert_eq!(
            spectral_tilt(&serde_json::json!([1, 2, 3])),
            Some([1., 2., 3.])
        );
        assert_eq!(spectral_tilt(&serde_json::json!([1, "bad", 3])), None);
        fs::remove_file(wav).unwrap();
        assert!(decode_summary(&dir).is_err());
        fs::remove_dir_all(dir).unwrap();
    }

    #[test]
    fn dense_notes_keep_sparse_stems_and_late_events() {
        let note = serde_json::json!({"pitch":42,"start_sec":0.0,"end_sec":0.5,"velocity":80});
        let mut dense = vec![note.clone(); 2500];
        dense.push(serde_json::json!({"pitch":40,"start_sec":240.0,"end_sec":240.5,"velocity":70}));
        let notes = decoded_notes(&serde_json::json!({"Bass":dense,"Vocals":[note]}));
        assert_eq!(notes.len(), 2000);
        assert!(notes.iter().any(|n| n.role == "Vocals"));
        assert!(
            notes
                .iter()
                .any(|n| n.role == "Bass" && n.start_sec == 240.)
        );
    }

    #[test]
    fn loads_summary_and_approves_hook_atomically() {
        let dir = make_temp_dir("approve");
        fs::write(
            dir.join("session_graph.json"),
            r#"{"song_id":"t1","hook_approved_by_human":false}"#,
        )
        .unwrap();
        fs::write(
            dir.join("run_manifest_v8.json"),
            r#"{
              "title": "Test V8",
              "preset_id": "opera_belico",
              "elapsed_sec": 1.25,
              "hook_approved_by_human": false,
              "artifacts": {"preview_wav": null,"mastered_wav":"master.wav"},
"lyria_interaction_id":"child",
"previous_interaction_id":"parent",
              "verification": {
                "passed": true,
                "audio_passed": true,
                "overall_score": 96.5,
                "macro_lift_db": 6.0,
                "inter_role_pocket_ms": 13.0,
                "axis_scores": {"guardrails": 100.0, "macro_dynamics": 100.0},
                "audio_metrics": {"duration_sec": 30.5, "rms_dbfs": -14.1, "peak_dbfs": -1.2,
                    "crest_db": 12.9, "side_mid": 0.41, "sound_signature": {"low_mono_corr": 0.991}},
                "hard_failures": []
              }
            }"#,
        )
        .unwrap();

        let s1 = load_v8_run_summary(&dir).unwrap();
        assert_eq!(s1.title, "Test V8");
        assert_eq!(s1.lyria_interaction_id.as_deref(), Some("child"));
        assert_eq!(s1.previous_interaction_id.as_deref(), Some("parent"));
        assert!(s1.mastered_wav.is_none());
        let master = dir.join("master.wav");
        fs::write(&master, []).unwrap();
        assert_eq!(
            load_v8_run_summary(&dir).unwrap().mastered_wav,
            Some(master)
        );
        assert!(s1.passed);
        assert!(!s1.hook_approved_by_human);
        assert_eq!(s1.axis_scores.len(), 2);
        assert_eq!(s1.duration_sec, Some(30.5));
        assert_eq!(s1.rms_dbfs, Some(-14.1));
        assert_eq!(s1.peak_dbfs, Some(-1.2));
        assert_eq!(s1.crest_db, Some(12.9));
        assert_eq!(s1.side_mid, Some(0.41));
        assert_eq!(s1.low_mono_corr, Some(0.991));

        approve_v8_hook_atomic(&dir).unwrap();
        let s2 = load_v8_run_summary(&dir).unwrap();
        assert!(s2.hook_approved_by_human);
        let _ = fs::remove_dir_all(&dir);
    }

    #[test]
    fn dotenv_loader_enforces_lyra_allowlist_and_ignores_placeholders() {
        let dir = make_temp_dir("dotenv");
        fs::write(
            dir.join(".env"),
            "# comment\n\
             LYRA_ACE_URL=\"https://example.invalid\"\n\
             LYRA_ACE_TOKEN=<your-colab-bearer-token>\n\
             PATH=/tmp/evil\n\
             LD_PRELOAD=/tmp/evil.so\n\
             LYRA_ENV=development\n",
        )
        .unwrap();

        let additions = [
            "LYRA_MODELS",
            "LYRA_STABLE_AUDIO_URL",
            "LYRA_STABLE_AUDIO_TOKEN",
            "STABILITY_API_KEY",
            "GEMINI_API_KEY",
        ];
        let mut raw = fs::read_to_string(dir.join(".env")).unwrap();
        for name in additions {
            raw.push_str(&format!("{name}=fixture\n"));
        }
        fs::write(dir.join(".env"), raw).unwrap();
        let mut parsed = parse_local_dotenv(&dir);
        for name in additions.into_iter().rev() {
            assert_eq!(parsed.pop(), Some((name.into(), "fixture".into())));
        }
        assert_eq!(
            parsed,
            vec![
                (
                    "LYRA_ACE_URL".to_string(),
                    "https://example.invalid".to_string()
                ),
                ("LYRA_ENV".to_string(), "development".to_string()),
            ]
        );
        let _ = fs::remove_dir_all(&dir);
    }
}
