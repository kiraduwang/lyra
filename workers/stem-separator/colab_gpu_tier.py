"""Hardware-aware Colab GPU tiering & CU budget guard for Lyra V7.

Auto-selects safe precision, batch size, offload policy, and allowed workloads across:
- Tier 0: Local CPU (0 CU) -> DSP, reference_dna, stem_compiler, REAPER, blind A-F ladder
- Tier 1: Colab L4 (24 GB VRAM) -> ACE-Step 1.5 XL (bf16), cover/lego/repaint, 2-stem BS-RoFormer
- Tier 2: Colab A100 (40/80 GB VRAM) -> 8-12 song Dry-Excitation LoRA training, fast batch scouts, optional YuE (80 GB only)
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class GPUTierProfile:
    tier: str                 # "cpu_local" | "colab_l4" | "colab_a100_40" | "colab_a100_80"
    device_name: str
    vram_gb: float
    dtype: str                # "float32" | "bfloat16"
    ace_xl_offload: bool
    scout_batch_size: int
    allow_lora_train: bool
    lora_grad_accum: int
    allow_yue_vocal_ideation: bool
    est_cu_per_hour: float


def select_gpu_tier(device_name: str | None, vram_gb: float = 0.0) -> GPUTierProfile:
    """Pure deterministic hardware router (unit-testable offline without CUDA)."""
    import math

    if not math.isfinite(vram_gb) or vram_gb < 0.0:
        raise ValueError(f"Invalid vram_gb: {vram_gb!r}")
    name = (device_name or "CPU").strip()
    upper = name.upper()
    if vram_gb <= 0.0 or "CPU" in upper:
        return GPUTierProfile(
            tier="cpu_local",
            device_name="CPU",
            vram_gb=0.0,
            dtype="float32",
            ace_xl_offload=True,
            scout_batch_size=0,
            allow_lora_train=False,
            lora_grad_accum=0,
            allow_yue_vocal_ideation=False,
            est_cu_per_hour=0.0,
        )
    if ("A100" in upper or "H100" in upper) and vram_gb >= 70.0:
        return GPUTierProfile(
            tier="colab_a100_80",
            device_name=name,
            vram_gb=vram_gb,
            dtype="bfloat16",
            ace_xl_offload=False,
            scout_batch_size=8,
            allow_lora_train=True,
            lora_grad_accum=1,
            allow_yue_vocal_ideation=True,
            est_cu_per_hour=13.0,
        )
    if "A100" in upper or "H100" in upper:
        return GPUTierProfile(
            tier="colab_a100_40",
            device_name=name,
            vram_gb=vram_gb,
            dtype="bfloat16",
            ace_xl_offload=False,
            scout_batch_size=8,
            allow_lora_train=True,
            lora_grad_accum=2,
            allow_yue_vocal_ideation=False,
            est_cu_per_hour=11.0,
        )
    if "L4" in upper or vram_gb >= 20.0:
        return GPUTierProfile(
            tier="colab_l4",
            device_name=name,
            vram_gb=vram_gb,
            dtype="bfloat16",
            ace_xl_offload=False,
            scout_batch_size=8,
            allow_lora_train=True,
            lora_grad_accum=4,
            allow_yue_vocal_ideation=False,
            est_cu_per_hour=1.7,
        )
    # Fallback for T4 (16 GB) or smaller consumer GPUs
    return GPUTierProfile(
        tier="colab_low_vram",
        device_name=name,
        vram_gb=vram_gb,
        dtype="bfloat16",
        ace_xl_offload=True,
        scout_batch_size=4,
        allow_lora_train=False,
        lora_grad_accum=8,
        allow_yue_vocal_ideation=False,
        est_cu_per_hour=1.2,
    )


def check_cu_budget(elapsed_minutes: float, tier: GPUTierProfile, max_cu: float) -> tuple[bool, float]:
    """Return (within_budget, estimated_cu_used) to enforce hard Colab CU caps."""
    if elapsed_minutes < 0 or max_cu < 0:
        raise ValueError("elapsed_minutes and max_cu must be non-negative")
    used = (elapsed_minutes / 60.0) * tier.est_cu_per_hour
    return used <= max_cu, round(used, 4)
