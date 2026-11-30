"""Session and long-term learner summaries."""

from __future__ import annotations

from typing import Any


def _accuracy(attempts: list[dict[str, Any]]) -> float:
    if not attempts:
        return 0.0
    return sum(bool(row["is_correct"]) for row in attempts) / len(attempts)


def _group_stats(attempts: list[dict[str, Any]], key: str) -> dict[str, dict[str, Any]]:
    groups: dict[str, list[dict[str, Any]]] = {}
    for attempt in attempts:
        label = str(attempt[key])
        groups.setdefault(label, []).append(attempt)
    return {
        label: {
            "attempts": len(rows),
            "correct": sum(bool(row["is_correct"]) for row in rows),
            "accuracy": _accuracy(rows),
            "low_data": len(rows) < 5,
        }
        for label, rows in sorted(groups.items())
    }


def difficulty_distribution(attempts: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Actual count and share of answered questions for every level (including empty ones)."""
    total = len(attempts)
    result: dict[str, dict[str, Any]] = {}
    for level in ("1", "2", "3"):
        count = sum(1 for row in attempts if str(row["difficulty"]) == level)
        result[level] = {"count": count, "percent": (count / total * 100) if total else 0.0}
    return result


def build_session_report(database: Any, session_id: int, user_id: int, topic: str) -> dict[str, Any]:
    session_attempts = database.get_attempts(user_id, session_id=session_id)
    session_topics = {attempt["topic"] for attempt in session_attempts}
    historical = [attempt for attempt in database.get_attempts(user_id) if attempt["topic"] in session_topics]
    historical_by_topic_difficulty: dict[str, dict[str, dict[str, Any]]] = {}
    for session_topic in session_topics:
        topic_history = [attempt for attempt in historical if attempt["topic"] == session_topic]
        level_stats = _group_stats(topic_history, "difficulty")
        for difficulty in ("1", "2", "3"):
            level_stats.setdefault(
                difficulty, {"attempts": 0, "correct": 0, "accuracy": 0.0, "low_data": True}
            )
        historical_by_topic_difficulty[session_topic] = level_stats
    correct = sum(bool(row["is_correct"]) for row in session_attempts)
    return {
        "session_id": session_id,
        "topic": topic,
        "attempts": len(session_attempts),
        "correct": correct,
        "accuracy": _accuracy(session_attempts),
        "by_difficulty": _group_stats(session_attempts, "difficulty"),
        "difficulty_distribution": difficulty_distribution(session_attempts),
        "by_topic": _group_stats(session_attempts, "topic"),
        "historical_topic": {
            "attempts": len([row for row in historical if row["topic"] == topic]),
            "correct": sum(bool(row["is_correct"]) for row in historical if row["topic"] == topic),
            "accuracy": _accuracy([row for row in historical if row["topic"] == topic]),
        },
        "historical_by_topic_difficulty": historical_by_topic_difficulty,
        "low_data": any(
            stats["low_data"]
            for level_stats in historical_by_topic_difficulty.values()
            for stats in level_stats.values()
        ),
    }


def build_user_report(database: Any, user_id: int) -> dict[str, Any]:
    attempts = database.get_attempts(user_id)
    return {
        "attempts": len(attempts),
        "correct": sum(bool(row["is_correct"]) for row in attempts),
        "accuracy": _accuracy(attempts),
        "by_topic": _group_stats(attempts, "topic"),
        "by_difficulty": _group_stats(attempts, "difficulty"),
        "low_data": len(attempts) < 5,
    }
