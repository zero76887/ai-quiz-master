"""Accuracy-banded difficulty mix and weighted fair scheduling.

The mix (share of easy / medium / hard questions) follows the cumulative accuracy
of the current session. A credit-based scheduler turns those shares into a
concrete difficulty level for every next question, without rounding quotas.
Pure Python, no dependency on the GUI or the database.
"""

from __future__ import annotations

from fractions import Fraction
from typing import Iterable

LEVELS = (1, 2, 3)  # 1 = easy, 2 = medium, 3 = hard
LEVEL_NAMES = {1: "سهل", 2: "متوسط", 3: "صعب"}

# Starting target before any answer: 50% easy, 25% medium, 25% hard.
BASE_MIX_PERCENT = (50, 25, 25)

# (upper accuracy bound in percent, inclusive; mix as easy/medium/hard percent).
# A band covers (previous bound, upper], so 50/60/70/80/90 belong to the lower band.
ACCURACY_BANDS: tuple[tuple[int, tuple[int, int, int]], ...] = (
    (50, (70, 15, 15)),
    (60, (60, 20, 20)),
    (70, (30, 35, 35)),
    (80, (20, 40, 40)),
    (90, (0, 40, 60)),
    (100, (0, 20, 80)),
)


def _to_mix(percent: Iterable[int]) -> dict[int, Fraction]:
    return {level: Fraction(value, 100) for level, value in zip(LEVELS, percent)}


def target_mix(correct: int, answered: int) -> tuple[int | None, dict[int, Fraction]]:
    """Return (band key, mix) for the cumulative session accuracy.

    The key is None for the base mix (nothing answered yet). Integer arithmetic
    keeps the 50/60/70/80/90 boundaries exact.
    """
    if answered <= 0:
        return None, _to_mix(BASE_MIX_PERCENT)
    for index, (upper, percent) in enumerate(ACCURACY_BANDS):
        if correct * 100 <= answered * upper:
            return index, _to_mix(percent)
    return len(ACCURACY_BANDS) - 1, _to_mix(ACCURACY_BANDS[-1][1])


class DifficultyScheduler:
    """Weighted fair scheduling: each pick adds every level's share to its credit,
    chooses the level with the highest credit, then charges that level one point."""

    def __init__(self) -> None:
        self._key: object = "unset"
        self._credits: dict[int, Fraction] = {level: Fraction(0) for level in LEVELS}

    @staticmethod
    def _shares(mix: dict[int, Fraction], available: set[int]) -> dict[int, Fraction]:
        levels = [level for level in LEVELS if level in available]
        total = sum(mix[level] for level in levels)
        if total > 0:
            # Exhausted levels give their share back proportionally.
            return {level: mix[level] / total for level in levels}
        # Every level with a non-zero share is exhausted: use the nearest level that remains.
        preferred = max(LEVELS, key=lambda level: (mix[level], level == 2))
        nearest = min(levels, key=lambda level: (abs(level - preferred), level))
        return {nearest: Fraction(1)}

    def choose(
        self,
        key: object,
        mix: dict[int, Fraction],
        available: set[int],
        forced: int | None = None,
    ) -> int | None:
        """Pick the next level. `forced` replays a past choice (used when resuming)."""
        if not available:
            return None
        if key != self._key:  # a new accuracy band starts with fresh credits
            self._key = key
            self._credits = {level: Fraction(0) for level in LEVELS}
        shares = self._shares(mix, available)
        for level, share in shares.items():
            self._credits[level] += share
        # Ties: higher target share first, then medium before easy/hard.
        chosen = forced if forced is not None else max(
            shares, key=lambda level: (self._credits[level], mix[level], level == 2)
        )
        self._credits[chosen] -= 1
        return chosen
