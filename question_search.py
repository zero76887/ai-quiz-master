"""Question filtering (Searching component)."""

from __future__ import annotations

from typing import Any


def search_candidates(
    questions: list[dict[str, Any]],
    topic: str,
    difficulty: int,
    used_ids: set[str],
) -> list[dict[str, Any]]:
    """Return unused questions of the chosen topic at exactly one difficulty level.

    A quiz never mixes topics; the difficulty level itself is decided by the
    session's difficulty mix (difficulty_mix.py).
    """
    return sorted(
        (
            {**question, "topic_relevance": 1.0}
            for question in questions
            if question["topic"] == topic
            and int(question["difficulty"]) == difficulty
            and question["id"] not in used_ids
        ),
        key=lambda question: str(question["id"]),
    )
