"""Interpretable learner estimates based on saved answer history."""

from __future__ import annotations

from typing import Iterable, Mapping, Any


def estimate_success(attempts: Iterable[Mapping[str, Any]]) -> float:
    """Return a smoothed correct-answer estimate; a new learner starts at 0.5."""
    rows = list(attempts)
    correct = sum(bool(row["is_correct"]) for row in rows)
    return (correct + 2) / (len(rows) + 4)


def learning_need(probability: float, attempts_count: int) -> float:
    """Prioritize weak or under-observed topic/difficulty groups."""
    p = min(max(float(probability), 0.0), 1.0)
    count = max(int(attempts_count), 0)
    return 0.7 * (1 - p) + 0.3 * (1 - min(count / 5, 1))
