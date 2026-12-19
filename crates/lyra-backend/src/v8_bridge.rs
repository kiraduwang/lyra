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
    pub axis_scores: Vec<(String, f64)>,
    pub sections: Vec<V8SectionArc>,
    pub hard_failures: Vec<String>,
}

/// Resolve the configured Python executable (prefers `LYRA_PYTHON`, never falls back to bare system Python).
pub fn resolve_lyra_python() -> Result<PathBuf> {
    if let Ok(raw) = std::env::var("LYRA_PYTHON") {
        let p = PathBuf::from(raw.trim());
        if p.is_file() {
            return Ok(p);
        }
    }
    bail!("Set LYRA_PYTHON to the existing splitter venv python executable before running V8 pipeline")
}

/// Execute the unified offline Lyra V8 pipeline (0 CU) and return a typed native summary.
pub fn run_v8_pipeline_offline(repo_root: &Path, req: &V8RunRequest) -> Result<V8RunSummary> {
    if !req.reference_wav.is_file() {
        bail!("Reference WAV not found: {}", req.reference_wav.display());
    }
    let py = resolve_lyra_python()?;
    let script = repo_root
        .join("workers")
        .join("stem-separator")
        .join("lyra_v8_pipeline.py");
    if !script.is_file() {
        bail!("Missing V8 pipeline script: {}", script.display());
    }

    let mut cmd = Command::new(&py);
    cmd.arg(&script)
        .arg("--reference")
        .arg(&req.reference_wav)
        .arg("--out-dir")
        .arg(&req.out_dir)
        .arg("--title")
        .arg(&req.title)
        .arg("--preset")
        .arg(&req.preset_id);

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

    let mut axis_scores = Vec::new();
    if let Some(obj) = ver["axis_scores"].as_object() {
        for (k, v) in obj {
            axis_scores.push((k.clone(), v.as_f64().unwrap_or(0.0)));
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

    let preview_wav = m["artifacts"]["preview_wav"]
        .as_str()
        .map(|rel| run_dir.join(rel))
        .filter(|p| p.is_file());

    let run_id = run_dir
        .file_name()
        .and_then(|n| n.to_str())
        .unwrap_or("v8_run")
        .to_string();

    Ok(V8RunSummary {
        run_id,
        run_dir: run_dir.to_path_buf(),
        title: m["title"].as_str().unwrap_or("Lyra V8").to_string(),
        preset_id: m["preset_id"].as_str().unwrap_or("opera_belico").to_string(),
        elapsed_sec: m["elapsed_sec"].as_f64().unwrap_or(0.0),
        overall_score: ver["overall_score"].as_f64().unwrap_or(0.0),
        passed: ver["passed"].as_bool().unwrap_or(false),
        audio_passed: ver["audio_passed"].as_bool(),
        macro_lift_db: ver["macro_lift_db"].as_f64().unwrap_or(0.0),
        inter_role_pocket_ms: ver["inter_role_pocket_ms"].as_f64().unwrap_or(0.0),
        hook_approved_by_human: hook_approved,
        preview_wav,
        axis_scores,
        sections,
        hard_failures,
    })
}

/// Atomically flip `hook_approved_by_human = true` in `run_dir/session_graph.json`.
pub fn approve_v8_hook_atomic(run_dir: &Path) -> Result<()> {
    let sg_path = run_dir.join("session_graph.json");
    let raw = fs::read_to_string(&sg_path)
        .with_context(|| format!("Missing {}", sg_path.display()))?;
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
              "artifacts": {"preview_wav": null},
              "verification": {
                "passed": true,
                "audio_passed": true,
                "overall_score": 96.5,
                "macro_lift_db": 6.0,
                "inter_role_pocket_ms": 13.0,
                "axis_scores": {"guardrails": 100.0, "macro_dynamics": 100.0},
                "hard_failures": []
              }
            }"#,
        )
        .unwrap();

        let s1 = load_v8_run_summary(&dir).unwrap();
        assert_eq!(s1.title, "Test V8");
        assert!(s1.passed);
        assert!(!s1.hook_approved_by_human);
        assert_eq!(s1.axis_scores.len(), 2);

        approve_v8_hook_atomic(&dir).unwrap();
        let s2 = load_v8_run_summary(&dir).unwrap();
        assert!(s2.hook_approved_by_human);
        let _ = fs::remove_dir_all(&dir);
    }
}
