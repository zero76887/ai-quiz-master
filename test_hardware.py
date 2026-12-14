"""Hardware-mode tests (mocked serial): python -m unittest test_hardware -v"""

from __future__ import annotations

import random
import unittest
from unittest import mock

import quiz_engine
from database import Database
from quiz_engine import QuizEngine

PY = "أساسيات Python"


class EngineTimerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.database = Database(":memory:")
        self.user_id = self.database.create_user("tester")["id"]

    def tearDown(self) -> None:
        self.database.close()

    def test_start_answer_timer_resets_elapsed(self) -> None:
        engine = QuizEngine(self.database, rng=random.Random(1))
        with mock.patch.object(quiz_engine, "perf_counter", side_effect=[100.0, 150.0, 152.5]):
            engine.start(self.user_id, PY, 3)  # question selected at t=100
            engine.start_answer_timer()  # answer window opens at t=150
            engine.submit(0)  # answered at t=152.5
        attempts = self.database.get_attempts(self.user_id, session_id=engine.session_id)
        self.assertAlmostEqual(attempts[0]["elapsed_seconds"], 2.5)

    def test_start_answer_timer_without_question_raises(self) -> None:
        engine = QuizEngine(self.database)
        with self.assertRaisesRegex(RuntimeError, "No active question."):
            engine.start_answer_timer()


if __name__ == "__main__":
    unittest.main()
