"""Weighted question scoring and deterministic candidate selection."""

from __future__ import annotations

from typing import Any

try:  # Support both direct scripts and package imports from another GUI.
    from .learner_model import learning_need
except ImportError:  # pragma: no cover - used when files are run from this folder.
    from learner_model import learning_need


def difficulty_fit(probability: float) -> float:
    """Score a predicted success chance: ideal is 60%-80%, fading to 0/1."""
    p = min(max(float(probability), 0.0), 1.0)
    if 0.60 <= p <= 0.80:
        return 1.0
    if p < 0.60:
        return p / 0.60
    return (1.0 - p) / 0.20


def score_question(
    question: dict[str, Any],
    probability: float,
    attempt_count: int,
    topic_relevance: float,
) -> float:
    del question  # The scored characteristics are passed explicitly for a small pure function.
    return (
        0.50 * difficulty_fit(probability)
        + 0.35 * learning_need(probability, attempt_count)
        + 0.15 * min(max(float(topic_relevance), 0.0), 1.0)
    )


def choose_best_question(
    candidates: list[dict[str, Any]],
    estimates: dict[tuple[str, int], tuple[float, int]],
    target_difficulty: int,
) -> dict[str, Any] | None:
    """Select the top candidate, preferring target difficulty and stable IDs on ties."""
    if not candidates:
        return None

    def ranking(question: dict[str, Any]) -> tuple[float, int, float, int, float, str]:
        probability, attempts = estimates.get((question["topic"], int(question["difficulty"])), (0.5, 0))
        score = score_question(question, probability, attempts, question["topic_relevance"])
        return (
            -score,
            abs(int(question["difficulty"]) - target_difficulty),
            -float(question["topic_relevance"]),
            # Optional tie-breakers supplied by the engine: unseen < missed < answered correctly.
            int(question.get("history_rank", 0)),
            float(question.get("shuffle_key", 0.0)),
            str(question["id"]),
        )

    selected = dict(sorted(candidates, key=ranking)[0])
    probability, attempts = estimates.get((selected["topic"], int(selected["difficulty"])), (0.5, 0))
    selected["predicted_success"] = probability
    selected["attempt_count"] = attempts
    selected["score"] = score_question(selected, probability, attempts, selected["topic_relevance"])
    return selected
