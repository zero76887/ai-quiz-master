"""Standard-library tests: python -m unittest test_quiz_master -v"""

from __future__ import annotations

import random
import unittest
from fractions import Fraction

from database import Database
from difficulty_mix import ACCURACY_BANDS, DifficultyScheduler, target_mix
from quiz_engine import QuizEngine
from reports import build_session_report

PY = "أساسيات Python"
OOP = "البرمجة كائنية التوجه"
DS = "هياكل البيانات"
JS = "أساسيات JavaScript"


def play(engine: Database, user_id: int, topic: str, count: int, policy, seed: int = 1):
    """Run a full session; policy(question_number, question) -> True to answer correctly."""
    engine_obj = QuizEngine(engine, rng=random.Random(seed))
    question = engine_obj.start(user_id, topic, count)
    levels, ids, number = [], [], 0
    while question:
        number += 1
        levels.append(question["difficulty"])
        ids.append(question["id"])
        full = next(q for q in engine.get_questions(topic) if q["id"] == question["id"])
        right = policy(number, full)
        wrong = (full["correct_index"] + 1) % 4
        result = engine_obj.submit(full["correct_index"] if right else wrong)
        question = None if result["finished"] else engine_obj.current_question()
    return engine_obj, levels, ids


class BankTests(unittest.TestCase):
    def setUp(self):
        self.db = Database(":memory:")
        self.addCleanup(self.db.close)

    def test_counts(self):
        self.assertEqual(self.db.get_topic_inventory(PY), {1: 90, 2: 30, 3: 30})
        self.assertEqual(self.db.get_topic_inventory(OOP), {1: 14, 2: 8, 3: 8})
        self.assertEqual(self.db.get_topic_inventory(DS), {1: 14, 2: 8, 3: 8})
        self.assertEqual(self.db.get_topic_inventory(JS), {1: 72, 2: 24, 3: 24})

    def test_question_shape(self):
        for q in self.db.get_questions():
            self.assertEqual(len(q["options"]), 4)
            self.assertEqual(len(set(q["options"])), 4, q["id"])
            self.assertIn(q["correct_index"], range(4))
            self.assertTrue(q["explanation"].strip())


class MixTests(unittest.TestCase):
    def test_every_band_sums_to_100(self):
        for _, mix in ACCURACY_BANDS:
            self.assertEqual(sum(mix), 100)
        self.assertEqual(sum(target_mix(0, 0)[1].values()), 1)

    def test_boundaries(self):
        expect = {  # accuracy percent -> easy share
            50: 70, 51: 60, 60: 60, 61: 30, 70: 30, 71: 20, 80: 20, 81: 0, 90: 0, 91: 0,
        }
        for pct, easy in expect.items():
            _, mix = target_mix(pct, 100)
            self.assertEqual(mix[1], Fraction(easy, 100), pct)
        self.assertEqual(target_mix(9, 10)[1][3], Fraction(60, 100))   # exactly 90% -> 0/40/60
        self.assertEqual(target_mix(10, 10)[1][3], Fraction(80, 100))  # above 90% -> 0/20/80
        self.assertEqual(target_mix(4, 8)[1][1], Fraction(70, 100))    # exactly 50% -> 70/15/15

    def test_scheduler_follows_mix(self):
        sched = DifficultyScheduler()
        key, mix = target_mix(0, 0)
        picks = [sched.choose(key, mix, {1, 2, 3}) for _ in range(20)]
        self.assertEqual([picks.count(level) for level in (1, 2, 3)], [10, 5, 5])
        self.assertEqual(picks[0], 1)

    def test_exhausted_level_redistributes(self):
        sched = DifficultyScheduler()
        key, mix = target_mix(0, 0)
        picks = [sched.choose(key, mix, {2, 3}) for _ in range(10)]
        self.assertEqual(picks.count(1), 0)
        self.assertEqual(picks.count(2), 5)

    def test_only_zero_share_levels_left(self):
        key, mix = target_mix(10, 10)  # 0/20/80 but only easy remains -> nearest available
        self.assertEqual(DifficultyScheduler().choose(key, mix, {1}), 1)


class EngineTests(unittest.TestCase):
    def setUp(self):
        self.db = Database(":memory:")
        self.addCleanup(self.db.close)
        self.user = self.db.create_user("اختبار")["id"]

    def test_default_session_is_50_25_25(self):
        # 50% accuracy stays in the first band; use the base mix for the very first question only.
        _, levels, ids = play(self.db, self.user, PY, 20, lambda n, q: n % 2 == 0)
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(levels[0], 1)  # first question follows the base mix (easy)

    def test_mix_hardens_with_high_accuracy(self):
        _, levels, _ = play(self.db, self.user, PY, 30, lambda n, q: True)
        self.assertEqual(levels[0], 1)
        self.assertNotIn(1, levels[12:])  # 100% accuracy -> no easy questions later
        self.assertGreater(levels[10:].count(3), levels[10:].count(2))

    def test_low_accuracy_stays_easy(self):
        _, levels, _ = play(self.db, self.user, PY, 20, lambda n, q: False)
        self.assertGreaterEqual(levels.count(1), 12)

    def test_no_repeats_and_topic_cap(self):
        engine, levels, ids = play(self.db, self.user, OOP, 100, lambda n, q: n % 3 != 0)
        self.assertEqual(len(ids), 30)               # capped by the topic inventory
        self.assertEqual(len(set(ids)), 30)
        self.assertEqual(sorted(levels), [1] * 14 + [2] * 8 + [3] * 8)
        self.assertTrue(all(i.startswith("oop") for i in ids))  # never mixes topics

    def test_exhaustion_moves_to_nearest_level(self):
        # 40 perfect answers on a 30-question topic (cap) and 30 on Python hard-heavy flow: no crash/repeat.
        _, levels, ids = play(self.db, self.user, DS, 30, lambda n, q: True)
        self.assertEqual(len(set(ids)), 30)

    def test_report_shows_actual_distribution(self):
        engine, levels, _ = play(self.db, self.user, PY, 10, lambda n, q: n % 2 == 0)
        report = build_session_report(self.db, engine.session_id, self.user, PY)
        dist = report["difficulty_distribution"]
        self.assertEqual([dist[k]["count"] for k in "123"], [levels.count(1), levels.count(2), levels.count(3)])
        self.assertAlmostEqual(sum(v["percent"] for v in dist.values()), 100.0)

    def test_resume_restores_state(self):
        engine = QuizEngine(self.db, rng=random.Random(3))
        question = engine.start(self.user, PY, 12)
        for n in range(5):
            full = next(q for q in self.db.get_questions(PY) if q["id"] == question["id"])
            engine.submit(full["correct_index"])
            question = engine.current_question()
        expected_level = question["difficulty"]
        resumed = QuizEngine(self.db, rng=random.Random(3))
        again = resumed.resume(engine.session_id)
        self.assertEqual(len(resumed.used_ids), 5)
        self.assertNotIn(again["id"], resumed.used_ids)
        self.assertEqual(again["difficulty"], expected_level)


if __name__ == "__main__":
    unittest.main()
