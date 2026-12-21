//! Core configuration, Windows Credential Manager vault, redacted secrets,
//! atomic SQLite WAL project snapshots, personal taste memory, and spend guards.

use anyhow::{Context, Result};
use rusqlite::{Connection, params};
use secrecy::{ExposeSecret, SecretString};
use serde::{Deserialize, Serialize};
use std::collections::BTreeMap;
use std::fmt;
use std::path::Path;
use std::time::{SystemTime, UNIX_EPOCH};

pub const KEYRING_SERVICE: &str = "lyra";
pub const KEYRING_OPENAI_ACCOUNT: &str = "openai_api_key";

/// Wrapper around `SecretString` guaranteeing zero accidental secret leakage
/// across `Debug`, `Display`, `tracing`, and error messages.
#[derive(Clone)]
pub struct ApiKeySecret(SecretString);

impl ApiKeySecret {
    pub fn new(raw: impl Into<String>) -> Self {
        Self(SecretString::from(raw.into()))
    }

    /// Expose the raw token ONLY at the final HTTPS Authorization header boundary.
    pub fn expose_for_header(&self) -> &str {
        self.0.expose_secret()
    }

    pub fn is_empty(&self) -> bool {
        self.0.expose_secret().trim().is_empty()
    }
}

impl fmt::Debug for ApiKeySecret {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("ApiKeySecret([REDACTED])")
    }
}

impl fmt::Display for ApiKeySecret {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("[REDACTED]")
    }
}

/// Windows Credential Manager backed secret store.
pub struct SecretVault;

impl SecretVault {
    pub fn store_openai_key(key: &ApiKeySecret) -> Result<()> {
        let entry = keyring::Entry::new(KEYRING_SERVICE, KEYRING_OPENAI_ACCOUNT)
            .context("failed to open Windows Credential Manager entry")?;
        entry
            .set_password(key.expose_for_header())
            .context("failed to store OpenAI API key in Windows Credential Manager")?;
        Ok(())
    }

    pub fn load_openai_key() -> Result<Option<ApiKeySecret>> {
        let entry = keyring::Entry::new(KEYRING_SERVICE, KEYRING_OPENAI_ACCOUNT)
            .context("failed to open Windows Credential Manager entry")?;
        match entry.get_password() {
            Ok(pw) if !pw.trim().is_empty() => Ok(Some(ApiKeySecret::new(pw))),
            Ok(_) => Ok(None),
            Err(keyring::Error::NoEntry) => Ok(None),
            Err(e) => Err(anyhow::anyhow!("credential manager error: {e}")),
        }
    }

    pub fn delete_openai_key() -> Result<()> {
        let entry = keyring::Entry::new(KEYRING_SERVICE, KEYRING_OPENAI_ACCOUNT)
            .context("failed to open Windows Credential Manager entry")?;
        match entry.delete_credential() {
            Ok(()) | Err(keyring::Error::NoEntry) => Ok(()),
            Err(e) => Err(anyhow::anyhow!("credential delete error: {e}")),
        }
    }
}

/// Sanitized Lyra runtime configuration (contains zero secrets).
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct LyraConfig {
    pub ui: UiConfig,
    pub resources: ResourceConfig,
    pub audio: AudioConfig,
    pub astra: AstraConfig,
    pub backend: BackendConfig,
    pub cloud_run: CloudRunConfig,
    pub reaper: ReaperConfig,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct UiConfig {
    pub theme: String,
    pub default_fps: u32,
    pub allow_120fps: bool,
    pub pause_when_unfocused: bool,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ResourceConfig {
    pub idle_worker_ttl_secs: u64,
    pub cpu_worker_threads: usize,
    pub disk_cache_lru_mb: u64,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct AudioConfig {
    pub mode: String,
    pub sample_rate: u32,
    pub ring_buffer_frames: usize,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct AstraConfig {
    pub model: String,
    pub default_reasoning_effort: String,
    pub listen_window_secs: u32,
    pub max_auto_polish_passes: u8,
    pub session_spend_cap_usd: f64,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct BackendConfig {
    pub mode: String,
    pub ace_draft_chunk_secs: f32,
    pub ace_draft_quant: String,
    pub ace_final_quant: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct CloudRunConfig {
    pub region: String,
    pub service_name: String,
    pub lora_job_name: String,
    pub proxy_bind: String,
    pub estimated_hourly_usd: f64,
    pub monthly_credit_allowance_usd: f64,
    pub warn_at_credit_pct: u8,
    pub hard_stop_at_credit_pct: u8,
    pub stop_cloud_on_app_exit: bool,
}

impl CloudRunConfig {
    /// Maximum dollar spend allowed before Lyra hard-stops & deletes Cloud Run (default 50% of credits).
    pub fn hard_stop_usd(&self) -> f64 {
        self.monthly_credit_allowance_usd.max(0.0)
            * (self.hard_stop_at_credit_pct.min(100) as f64 / 100.0)
    }

    pub fn warn_usd(&self) -> f64 {
        self.monthly_credit_allowance_usd.max(0.0)
            * (self.warn_at_credit_pct.min(100) as f64 / 100.0)
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ReaperConfig {
    pub mcp_package: String,
    pub transport: String,
}

impl Default for LyraConfig {
    fn default() -> Self {
        Self {
            ui: UiConfig {
                theme: "liquid_glass_dark".into(),
                default_fps: 60,
                allow_120fps: true,
                pause_when_unfocused: true,
            },
            resources: ResourceConfig {
                idle_worker_ttl_secs: 90,
                cpu_worker_threads: 6,
                disk_cache_lru_mb: 2048,
            },
            audio: AudioConfig {
                mode: "wasapi_shared".into(),
                sample_rate: 48_000,
                ring_buffer_frames: 4096,
            },
            astra: AstraConfig {
                model: "gpt-6.3-astra".into(),
                default_reasoning_effort: "medium".into(),
                listen_window_secs: 14,
                max_auto_polish_passes: 2,
                session_spend_cap_usd: 5.0,
            },
            backend: BackendConfig {
                mode: "local_cpu_gguf".into(),
                ace_draft_chunk_secs: 30.72,
                ace_draft_quant: "Q4_0".into(),
                ace_final_quant: "Q8_0".into(),
            },
            cloud_run: CloudRunConfig {
                region: "us-central1".into(),
                service_name: "lyra-l4-service".into(),
                lora_job_name: "lyra-l4-lora-job".into(),
                proxy_bind: "127.0.0.1:8790".into(),
                estimated_hourly_usd: 1.08,
                monthly_credit_allowance_usd: 10.0,
                warn_at_credit_pct: 35,
                hard_stop_at_credit_pct: 50,
                stop_cloud_on_app_exit: true,
            },
            reaper: ReaperConfig {
                mcp_package: "twelvetake-reaper-mcp==1.13.0".into(),
                transport: "stdio".into(),
            },
        }
    }
}

impl LyraConfig {
    pub fn load_or_default(path: &Path) -> Result<Self> {
        if !path.exists() {
            return Ok(Self::default());
        }
        let text = std::fs::read_to_string(path)
            .with_context(|| format!("failed to read config at {}", path.display()))?;
        toml::from_str(&text).context("failed to parse config TOML")
    }

    /// Enforce strict local loopback binding (never 0.0.0.0).
    pub fn validate_local_isolation(&self) -> Result<()> {
        if !self.cloud_run.proxy_bind.starts_with("127.0.0.1:") {
            anyhow::bail!(
                "cloud_run.proxy_bind must bind strictly to 127.0.0.1, got {}",
                self.cloud_run.proxy_bind
            );
        }
        if self.reaper.transport != "stdio" {
            anyhow::bail!(
                "reaper.transport must be stdio for zero-socket isolation, got {}",
                self.reaper.transport
            );
        }
        Ok(())
    }
}

/// Hard client-side spend guard for both Astra API and Cloud Run L4 sessions.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct SpendGuard {
    pub cap_usd: f64,
    pub spent_usd: f64,
}

impl SpendGuard {
    pub fn new(cap_usd: f64) -> Self {
        Self {
            cap_usd: cap_usd.max(0.0),
            spent_usd: 0.0,
        }
    }

    pub fn record(&mut self, delta_usd: f64) -> Result<()> {
        let next = self.spent_usd + delta_usd.max(0.0);
        if next > self.cap_usd {
            anyhow::bail!(
                "Session spend cap reached (${:.4} > cap ${:.2}). Increase cap in Studio Details to continue.",
                next,
                self.cap_usd
            );
        }
        self.spent_usd = next;
        Ok(())
    }

    pub fn remaining(&self) -> f64 {
        (self.cap_usd - self.spent_usd).max(0.0)
    }
}

/// Compact personal taste memory updated from A/B/C wins and Keep/Undo actions.
#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct TasteMemory {
    pub preferences: Vec<String>,
    pub stem_bias_db: BTreeMap<String, f32>,
}

impl TasteMemory {
    pub fn record_preference(&mut self, note: impl Into<String>) {
        let note = note.into();
        if !self.preferences.contains(&note) {
            self.preferences.push(note);
            if self.preferences.len() > 12 {
                self.preferences.remove(0);
            }
        }
    }
}

/// Atomic SQLite WAL snapshot store so crashes never lose work.
pub struct SnapshotStore {
    conn: Connection,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ProjectSnapshot {
    pub id: i64,
    pub created_unix: i64,
    pub label: String,
    pub state_json: String,
}

impl SnapshotStore {
    pub fn open(path: &Path) -> Result<Self> {
        let conn = Connection::open(path)?;
        conn.pragma_update(None, "journal_mode", "WAL")?;
        conn.pragma_update(None, "synchronous", "NORMAL")?;
        conn.execute(
            "CREATE TABLE IF NOT EXISTS snapshots (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                created_unix INTEGER NOT NULL,
                label TEXT NOT NULL,
                state_json TEXT NOT NULL
            )",
            [],
        )?;
        Ok(Self { conn })
    }

    pub fn save_snapshot(&self, label: &str, state_json: &str) -> Result<i64> {
        let now = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap_or_default()
            .as_secs() as i64;
        self.conn.execute(
            "INSERT INTO snapshots (created_unix, label, state_json) VALUES (?1, ?2, ?3)",
            params![now, label, state_json],
        )?;
        Ok(self.conn.last_insert_rowid())
    }

    pub fn latest(&self) -> Result<Option<ProjectSnapshot>> {
        let mut stmt = self.conn.prepare(
            "SELECT id, created_unix, label, state_json FROM snapshots ORDER BY id DESC LIMIT 1",
        )?;
        let mut rows = stmt.query([])?;
        if let Some(row) = rows.next()? {
            Ok(Some(ProjectSnapshot {
                id: row.get(0)?,
                created_unix: row.get(1)?,
                label: row.get(2)?,
                state_json: row.get(3)?,
            }))
        } else {
            Ok(None)
        }
    }
}

/// Deterministic BLAKE3 hash for streaming audio files / cache keys.
pub fn blake3_hex(bytes: &[u8]) -> String {
    blake3::hash(bytes).to_hex().to_string()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn secret_never_leaks_in_debug_or_display() {
        let synthetic = format!("{}-{}", "synthetic_key", "999988887777");
        let secret = ApiKeySecret::new(synthetic);
        let dbg = format!("{secret:?}");
        let disp = format!("{secret}");
        assert!(!dbg.contains("synthetic_key"));
        assert!(!disp.contains("synthetic_key"));
        assert_eq!(disp, "[REDACTED]");
        assert_eq!(dbg, "ApiKeySecret([REDACTED])");
    }

    #[test]
    fn spend_guard_enforces_hard_cap() {
        let mut guard = SpendGuard::new(1.00);
        assert!(guard.record(0.60).is_ok());
        assert!(guard.record(0.50).is_err());
    }

    #[test]
    fn local_isolation_rejects_wildcard_bind() {
        let mut cfg = LyraConfig::default();
        assert!(cfg.validate_local_isolation().is_ok());
        cfg.cloud_run.proxy_bind = "0.0.0.0:8790".into();
        assert!(cfg.validate_local_isolation().is_err());
    }
}
