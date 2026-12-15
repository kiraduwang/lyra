"""ACE-Step 1.5 LoRA Serving Client & Trigger Utilities (Lyra v5).

Designed to be imported directly by `colab_ace_client.py` and `scripts/lyra_hybrid_daw.py`
without overwriting existing local pipeline edits.
"""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from typing import Any, Dict, Optional


def prepend_trigger(caption: str, trigger: Optional[str]) -> str:
    """Prepend a LoRA activation trigger tag once without mutating structural tags."""
    trig = (trigger or "").strip()
    cap = (caption or "").strip()
    if not trig:
        return cap
    if not cap:
        return trig
    if cap.lower().startswith(trig.lower()):
        return cap
    return f"{trig}, {cap}"


def _auth_headers(api_token: Optional[str]) -> Dict[str, str]:
    from colab_ace_client import require_remote_gpu
    require_remote_gpu()
    headers = {"Content-Type": "application/json"}
    token = (api_token or os.environ.get("LYRA_COLAB_TOKEN") or "").strip()
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


def load_lora(
    lora_path: str,
    scale: float = 0.75,
    base_url: Optional[str] = None,
    api_token: Optional[str] = None,
    adapter_name: str = "ceranegra",
    timeout_sec: float = 60.0,
) -> Dict[str, Any]:
    """Load & scale a trained LoRA adapter via the Colab `/lyra_lora_load` bridge."""
    path_clean = (lora_path or "").strip()
    if not path_clean:
        raise ValueError("lora_path must be a non-empty path to an adapter directory or .safetensors file")
    if not (0.0 <= float(scale) <= 1.5):
        raise ValueError(f"lora scale out of range [0.0, 1.5]: {scale}")

    url_root = (base_url or os.environ.get("LYRA_COLAB_URL") or "").strip().rstrip("/")
    if not url_root:
        raise ValueError("base_url (or LYRA_COLAB_URL) is required")

    payload = {
        "lora_path": path_clean,
        "scale": float(scale),
        "adapter_name": adapter_name,
    }
    req = urllib.request.Request(
        f"{url_root}/lyra_lora_load",
        data=json.dumps(payload).encode("utf-8"),
        headers=_auth_headers(api_token),
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
            body = resp.read().decode("utf-8")
            return json.loads(body) if body else {"status": "ok", **payload}
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"Colab /lyra_lora_load failed (HTTP {exc.code}): {detail}") from exc


def get_lora_status(
    base_url: Optional[str] = None,
    api_token: Optional[str] = None,
    timeout_sec: float = 15.0,
) -> Dict[str, Any]:
    """Query `/health` for `active_lora` and adapter scale."""
    url_root = (base_url or os.environ.get("LYRA_COLAB_URL") or "").strip().rstrip("/")
    if not url_root:
        raise ValueError("base_url (or LYRA_COLAB_URL) is required")
    req = urllib.request.Request(f"{url_root}/health", headers=_auth_headers(api_token), method="GET")
    with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
        data = json.loads(resp.read().decode("utf-8"))
        return {
            "active_lora": data.get("active_lora"),
            "lora_scale": data.get("lora_scale"),
            "model": data.get("model"),
        }
