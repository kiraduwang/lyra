//! Pluggable `GenerationBackend` trait (Local CPU GGUF / Cloud Run L4 / Local GPU Auto)
//! with strict single-active-model residency and configurable 90s idle worker eviction.

use anyhow::Result;
use serde::{Deserialize, Serialize};
use std::time::{Duration, Instant};

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
pub enum BackendMode {
    LocalCpuGguf,
    CloudRunL4,
    LocalGpuAuto,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
pub enum ModelKind {
    AceFlashHookQ4,
    AceFlashFullQ8,
    StableAudio3Small,
    StableAudio3MediumL4,
    StemSeparatorCpu,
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

/// Tracks the single active local/cloud AI worker and enforces TTL eviction.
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
        if let (Some(model), Some(ts)) = (self.active_model, self.last_used) {
            if ts.elapsed() >= self.ttl {
                self.active_model = None;
                self.last_used = None;
                return Some(model);
            }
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
