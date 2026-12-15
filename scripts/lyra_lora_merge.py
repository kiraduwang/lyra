"""Merge adapters inside an approved Colab GPU environment."""
import argparse
import math
from pathlib import Path


def validate_merge(adapters, weights, method):
    if method not in {"ties", "dare_linear"}:
        raise ValueError("Choose ties or dare_linear")
    if not 2 <= len(adapters) <= 3 or len(adapters) != len(weights):
        raise ValueError("Supply matching weights for two or three adapters")
    if any(not math.isfinite(w) for w in weights) or not any(weights):
        raise ValueError("Weights must be finite and at least one must be nonzero")


def merge(base, adapters, weights, method, output, density=.5, seed=42):
    validate_merge(adapters, weights, method)
    if not 0 < density <= 1 or Path(output).exists():
        raise ValueError("Choose density in (0, 1] and a new output directory")
    if not Path("/content").is_dir():
        raise RuntimeError("LoRA merge is a Colab operation")
    import torch
    from peft import PeftModel
    from acestep.training_v2.model_loader import load_decoder_for_training

    gpu = torch.cuda.get_device_properties(0)
    if not (("A100" in gpu.name and gpu.total_memory >= 75 * 2**30) or "L4" in gpu.name):
        raise RuntimeError("LoRA merge requires Colab L4 or A100 80GB")
    torch.manual_seed(seed)
    model = load_decoder_for_training(str(Path(base).parent), Path(base).name, "cpu", "bf16")
    names = [f"source_{i}" for i in range(len(adapters))]
    decoder = PeftModel.from_pretrained(model.decoder, str(adapters[0]), adapter_name=names[0])
    for path, name in zip(adapters[1:], names[1:]):
        decoder.load_adapter(str(path), adapter_name=name)
    decoder.add_weighted_adapter(names, weights, "merged", combination_type=method, density=density)
    if not all(torch.isfinite(p).all().item() for name, p in decoder.named_parameters() if ".merged." in name):
        raise RuntimeError("Non-finite merged LoRA")
    decoder.save_pretrained(output, selected_adapters=["merged"])
    return Path(output) / "merged"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", required=True, type=Path)
    parser.add_argument("--adapter", action="append", required=True, type=Path)
    parser.add_argument("--weight", action="append", required=True, type=float)
    parser.add_argument("--method", choices=["ties", "dare_linear"], default="ties")
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    print(merge(args.base, args.adapter, args.weight, args.method, args.output))


if __name__ == "__main__":
    main()
