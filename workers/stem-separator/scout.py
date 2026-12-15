"""Vector math shared with the Colab scout. Model inference stays in Colab."""
import numpy as np


def unit(vector):
    vector = np.asarray(vector, dtype=np.float32)
    norm = np.linalg.norm(vector)
    if vector.ndim != 1 or not np.isfinite(norm) or norm <= 0:
        raise ValueError("Expected finite nonzero embedding")
    return vector / norm


def cosine(left, right):
    return float(unit(left) @ unit(right))


def dual_polarity_margin(vector, positive, negative):
    return cosine(vector, positive) - 0.35 * cosine(vector, negative)


def pick_slots(candidates):
    """Take quality as the primary rank and require a distinct wildcard."""
    ranked = sorted(candidates, key=lambda row: row["score"], reverse=True)
    best = ranked[0]
    eligible = [row for row in ranked[1:] if row["id"] != best["id"] and
                row["score"] >= best["score"] - 0.15]
    if not eligible:
        raise ValueError("No distinct high-quality wildcard")
    return best, min(eligible, key=lambda row: cosine(best["embedding"], row["embedding"]))
