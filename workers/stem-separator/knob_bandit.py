"""Deterministic when a seeded random.Random is supplied."""
import random

ARMS = ("balanced", "grip", "arc", "space")


def arm_counts(rows, genre_lane):
    counts = {arm: [1, 1] for arm in ARMS}
    for row in rows:
        arm = row.get("knob_arm")
        verdict = row.get("verdict")
        if row.get("genre_lane") == genre_lane and arm in counts and verdict in {"winner", "rejected"}:
            counts[arm][verdict == "rejected"] += 1
    return counts


def choose_arm(rows, genre_lane, rng=None):
    rng = rng or random.Random()
    return max(arm_counts(rows, genre_lane).items(), key=lambda item: rng.betavariate(*item[1]))[0]
