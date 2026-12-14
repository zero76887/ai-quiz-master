"""GUI-independent quiz session orchestration."""

from __future__ import annotations

import random
from time import perf_counter
from typing import Any

try:  # Support both direct scripts and package imports from another GUI.
    from .difficulty_mix import DifficultyScheduler, target_mix
    from .learner_model import estimate_success
    from .question_optimizer import choose_best_question
    from .question_search import search_candidates
except ImportError:  # pragma: no cover - used when files are run from this folder.
    from difficulty_mix import DifficultyScheduler, target_mix
    from learner_model import estimate_success
    from question_optimizer import choose_best_question
    from question_search import search_candidates


class QuizEngine:
    """Runs a quiz without importing or depending on Tkinter.

    The difficulty level of every next question comes from the session's
    accuracy-banded mix (difficulty_mix.py); the Optimization score then picks
    the best question inside that level.
    """

    def __init__(self, database: Any, rng: random.Random | None = None) -> None:
        self.database = database
        self._rng = rng or random.Random()
        self.session_id: int | None = None
        self.user_id: int | None = None
        self.topic = ""
        self.planned_count = 0
        self.target_difficulty = 2  # level chosen for the current question
        self.used_ids: set[str] = set()
        self._current: dict[str, Any] | None = None
        self._question_started = 0.0
        self._session_answers: list[bool] = []
        self._scheduler = DifficultyScheduler()

    def start(self, user_id: int, topic: str, planned_count: int = 20) -> dict[str, Any]:
        if not topic:
            raise ValueError("اختر موضوعًا لبدء الاختبار.")
        topic_questions = self.database.get_questions(topic)
        if not topic_questions:
            raise ValueError("لا توجد أسئلة لهذا الموضوع حتى الآن.")
        # A quiz never mixes topics, so its length is capped by this topic's inventory.
        capacity = len(topic_questions)
        count = max(1, min(int(planned_count), capacity))
        self.user_id = int(user_id)
        self.topic = topic
        self.planned_count = count
        self.used_ids = set()
        self._session_answers = []
        self._scheduler = DifficultyScheduler()
        self.session_id = self.database.create_session(self.user_id, topic, count)
        self._select_next()
        if self._current is None:
            self.database.finish_session(self.session_id)
            raise ValueError("لم أتمكن من العثور على أسئلة غير مستخدمة.")
        return self.current_question() or {}

    def current_question(self) -> dict[str, Any] | None:
        if self._current is None:
            return None
        self._question_started = perf_counter()
        return {
            key: self._current[key]
            for key in ("id", "topic", "difficulty", "text", "options")
        }

    def start_answer_timer(self) -> None:
        """Restart response timing, e.g. when a hardware answer window opens."""
        if self._current is None:
            raise RuntimeError("No active question.")
        self._question_started = perf_counter()

    def resume(self, session_id: int) -> dict[str, Any] | None:
        """Restore an unfinished session from its persisted answers.

        The scheduler's credits are rebuilt by replaying the saved levels, so a
        resumed quiz continues with the same mix state it had when it stopped.
        """
        session = self.database.get_session(session_id)
        if session is None or session["finished_at"] is not None:
            raise ValueError("جلسة الاختبار غير موجودة أو منتهية بالفعل.")
        self.session_id = int(session["id"])
        self.user_id = int(session["user_id"])
        self.topic = str(session["topic"])
        self.planned_count = int(session["planned_count"])
        self.used_ids = set()
        self._session_answers = []
        self._scheduler = DifficultyScheduler()
        topic_questions = self.database.get_questions(self.topic)
        for attempt in self.database.get_attempts(self.user_id, session_id=self.session_id):
            available = {
                int(q["difficulty"]) for q in topic_questions if q["id"] not in self.used_ids
            }
            key, mix = target_mix(sum(self._session_answers), len(self._session_answers))
            self._scheduler.choose(key, mix, available, forced=int(attempt["difficulty"]))
            self.used_ids.add(attempt["question_id"])
            self._session_answers.append(bool(attempt["is_correct"]))
        if len(self.used_ids) >= self.planned_count:
            self.finish()
            self._current = None
            return None
        self._select_next()
        if self._current is None:
            self.finish()
            return None
        return self.current_question()

    def submit(self, selected_index: int) -> dict[str, Any]:
        if self._current is None or self.session_id is None or self.user_id is None:
            raise RuntimeError("لا يوجد سؤال مفتوح للإجابة عنه.")
        if not isinstance(selected_index, int) or selected_index not in range(4):
            raise ValueError("اختر إجابة من الاختيارات الأربعة.")

        question = self._current
        is_correct = selected_index == question["correct_index"]
        elapsed = max(0.0, perf_counter() - self._question_started)
        self.database.record_attempt(
            self.session_id,
            self.user_id,
            question["id"],
            selected_index,
            is_correct,
            elapsed,
        )
        self.used_ids.add(question["id"])
        self._session_answers.append(is_correct)

        result = {
            "is_correct": is_correct,
            "correct_index": question["correct_index"],
            "selected_index": selected_index,
            "explanation": question["explanation"],
            "question_text": question["text"],
            "options": list(question["options"]),
            "topic": question["topic"],
            "difficulty": question["difficulty"],
            "question_id": question["id"],
            "answered_count": len(self.used_ids),
            "planned_count": self.planned_count,
        }
        if len(self.used_ids) >= self.planned_count:
            self.finish()
            self._current = None
            result["finished"] = True
        else:
            self._select_next()
            result["finished"] = self._current is None
            if result["finished"]:
                self.finish()
        return result

    def finish(self) -> None:
        if self.session_id is not None:
            self.database.finish_session(self.session_id)

    def _select_next(self) -> None:
        assert self.user_id is not None
        topic_questions = self.database.get_questions(self.topic)
        unused = [q for q in topic_questions if q["id"] not in self.used_ids]
        available = {int(q["difficulty"]) for q in unused}

        # 1) Decide the level from the cumulative accuracy of this session.
        key, mix = target_mix(sum(self._session_answers), len(self._session_answers))
        level = self._scheduler.choose(key, mix, available)
        if level is None:
            self._current = None
            return
        self.target_difficulty = level

        # 2) Search inside the topic and level, then let Optimization choose.
        candidates = search_candidates(topic_questions, self.topic, level, self.used_ids)
        history = self.database.get_attempts(self.user_id)
        by_group: dict[tuple[str, int], list[dict[str, Any]]] = {}
        last_result: dict[str, bool] = {}
        for attempt in history:
            by_group.setdefault((attempt["topic"], int(attempt["difficulty"])), []).append(attempt)
            last_result[attempt["question_id"]] = bool(attempt["is_correct"])
        estimates = {
            group: (estimate_success(attempts), len(attempts))
            for group, attempts in by_group.items()
        }
        # Tie-breakers only: unseen questions first, then ones missed before, then a random order.
        for question in candidates:
            seen = last_result.get(question["id"])
            question["history_rank"] = 0 if seen is None else (1 if not seen else 2)
            question["shuffle_key"] = self._rng.random()
        self._current = choose_best_question(candidates, estimates, level)
