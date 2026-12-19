//! Pluggable `GenerationBackend` trait (Local CPU GGUF / Google Colab L4-T4 GPU / Local GPU Auto)
//! with strict single-active-model residency, 90s idle worker eviction, and 50% Colab unit cap.

use anyhow::{bail, Result};
use serde::{Deserialize, Serialize};
use std::time::{Duration, Instant};

pub mod v8_bridge;

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
pub enum BackendMode {
    LocalCpuGguf,
    ColabL4Gpu,
    ColabT4Gpu,
    LocalGpuAuto,
}

impl BackendMode {
    pub fn label(self) -> &'static str {
        match self {
            Self::LocalCpuGguf => "Local · $0",
            Self::ColabL4Gpu => "Colab L4 · Included",
            Self::ColabT4Gpu => "Colab T4 · Included",
            Self::LocalGpuAuto => "Local GPU · $0",
        }
    }

    pub fn colab_units_per_hour(self) -> f64 {
        match self {
            Self::ColabL4Gpu => 5.0,
            Self::ColabT4Gpu => 2.0,
            _ => 0.0,
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
pub enum ModelKind {
    AceFlashHookQ4,
    AceFlashFullQ8,
    StableAudio3Small,
    StableAudio3MediumColab,
    StemSeparatorCpu,
    StemSeparatorRoformerColab,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct GenerationRequest {
    pub prompt: String,
    pub model: ModelKind,
    pub duration_secs: f32,
    pub inpaint_bars: Option<(u32, u32)>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct GenerationHandle {
    pub job_id: String,
    pub mode: BackendMode,
    pub model: ModelKind,
    pub status: String,
}

/// Tracks monthly Google AI Pro Colab compute units with a hard 50% stop
/// and 35% early warning (zero credit-card overage risk).
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ColabUnitBudget {
    pub monthly_units: f64,
    pub used_units: f64,
    pub warn_pct: u8,
    pub hard_stop_pct: u8,
}

impl Default for ColabUnitBudget {
    fn default() -> Self {
        Self {
            monthly_units: 200.0, // Google AI Pro: 200 CU/month (~500 songs @ 0.38 CU/30s)
            used_units: 0.0,
            warn_pct: 35,
            hard_stop_pct: 50, // 50% safety cap = 100 CU/month (~263 songs, $0 overage)
        }
    }
}

impl ColabUnitBudget {
    pub const CU_PER_30S_ACE_L4: f64 = 0.38;

    pub fn remaining_safe_songs(&self) -> u32 {
        let rem_cu = (self.hard_stop_units() - self.used_units).max(0.0);
        (rem_cu / Self::CU_PER_30S_ACE_L4).floor() as u32
    }
    pub fn hard_stop_units(&self) -> f64 {
        self.monthly_units * (self.hard_stop_pct.min(100) as f64 / 100.0)
    }

    pub fn warn_units(&self) -> f64 {
        self.monthly_units * (self.warn_pct.min(100) as f64 / 100.0)
    }

    pub fn is_warning(&self) -> bool {
        self.used_units >= self.warn_units()
    }

    pub fn record_usage(&mut self, units: f64) -> Result<()> {
        let next = self.used_units + units.max(0.0);
        if next > self.hard_stop_units() {
            bail!(
                "Colab compute unit 50% safety cap reached ({:.1} / {:.1} units). Switched back to Local CPU ($0).",
                next,
                self.monthly_units
            );
        }
        self.used_units = next;
        Ok(())
    }
}

/// Tracks the single active local/Colab AI worker and enforces TTL eviction.
pub struct WorkerResidency {
    pub active_model: Option<ModelKind>,
    pub last_used: Option<Instant>,
    pub ttl: Duration,
}

impl WorkerResidency {
    pub fn new(ttl_secs: u64) -> Self {
        Self {
            active_model: None,
            last_used: None,
            ttl: Duration::from_secs(ttl_secs),
        }
    }

    /// Evict any different model before loading `requested` (Single-Active-Model Rule).
    pub fn activate(&mut self, requested: ModelKind) -> Option<ModelKind> {
        let evicted = match self.active_model {
            Some(prev) if prev != requested => Some(prev),
            _ => None,
        };
        self.active_model = Some(requested);
        self.last_used = Some(Instant::now());
        evicted
    }

    /// Auto-evict if idle past TTL.
    pub fn sweep_idle(&mut self) -> Option<ModelKind> {
        if let (Some(model), Some(ts)) = (self.active_model, self.last_used)
            && ts.elapsed() >= self.ttl {
                self.active_model = None;
                self.last_used = None;
                return Some(model);
            }
        None
    }

    /// Explicit 1-click "Unload Model" from Studio Details.
    pub fn unload_now(&mut self) -> Option<ModelKind> {
        self.last_used = None;
        self.active_model.take()
    }
}

pub trait GenerationBackend: Send + Sync {
    fn mode(&self) -> BackendMode;
    fn submit(&mut self, req: &GenerationRequest) -> Result<GenerationHandle>;
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn single_active_model_evicts_previous_and_unloads_cleanly() {
        let mut res = WorkerResidency::new(90);
        assert_eq!(res.activate(ModelKind::AceFlashHookQ4), None);
        assert_eq!(
            res.activate(ModelKind::StableAudio3Small),
            Some(ModelKind::AceFlashHookQ4)
        );
        assert_eq!(res.unload_now(), Some(ModelKind::StableAudio3Small));
        assert_eq!(res.active_model, None);
    }

    #[test]
    fn colab_unit_budget_enforces_50_percent_hard_stop() {
        let mut b = ColabUnitBudget::default(); // 200 CU/mo, 50% stop = 100 CU (~263 songs)
        assert!(b.record_usage(72.0).is_ok());
        assert!(b.is_warning());
        assert!(b.record_usage(30.0).is_err());
    }
}
