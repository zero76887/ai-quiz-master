"""Hardware-mode tests (mocked serial): python -m unittest test_hardware -v"""

from __future__ import annotations

import random
import sys
import time
import unittest
from unittest import mock

import hardware_protocol as hp
import quiz_engine
import serial_manager as sm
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


class ProtocolTests(unittest.TestCase):
    def test_sanitize_replaces_pipe_newline_tab_and_collapses_spaces(self) -> None:
        self.assertEqual(hp.sanitize_field("a|b\n c\t\td"), "a/b c d")

    def test_text_limits_derive_from_phase_times(self) -> None:
        self.assertEqual(hp.QUESTION_MAX_CHARS, 54)
        self.assertEqual(hp.OPTION_MAX_CHARS, 34)

    def test_format_question_matches_spec(self) -> None:
        question = {"id": "bas-e-001", "text": "What is 3 + 2?", "options": ["5", "6", "32", "1"]}
        self.assertEqual(hp.format_question(question), "Q|bas-e-001|What is 3 + 2?|5|6|32|1")

    def test_format_question_sanitizes_every_field(self) -> None:
        question = {"id": "x", "text": "a||b\nc", "options": ["p|q", "r", "s", "t"]}
        line = hp.format_question(question)
        self.assertEqual(line, "Q|x|a//b c|p/q|r|s|t")
        self.assertEqual(line.count("|"), 6)

    def test_format_result_and_end(self) -> None:
        self.assertEqual(hp.format_result("x", True, 3, 4, 2), "RESULT|x|1|3|4|2")
        self.assertEqual(hp.format_result("x", False, 3, 4, 2), "RESULT|x|0|3|4|2")
        self.assertEqual(hp.format_end(3, 4), "END|3|4")

    def test_parse_valid_lines(self) -> None:
        self.assertEqual(hp.parse_device_line("READY"), hp.DeviceEvent("READY"))
        self.assertEqual(hp.parse_device_line("ANSWER_READY|q1"), hp.DeviceEvent("ANSWER_READY", "q1"))
        self.assertEqual(hp.parse_device_line("ANSWER|q1|3"), hp.DeviceEvent("ANSWER", "q1", 3))
        self.assertEqual(hp.parse_device_line("TIMEOUT|q1"), hp.DeviceEvent("TIMEOUT", "q1"))
        self.assertEqual(hp.parse_device_line("NEXT|q1\r\n"), hp.DeviceEvent("NEXT", "q1"))

    def test_parse_rejects_malformed(self) -> None:
        for line in ("", "ANSWER|x", "ANSWER|x|4", "ANSWER|x|-1", "ANSWER|x|a", "ANSWER|x|1|2", "ANSWER||1",
                     "ANSWER_READY", "garbage", "READY|extra", "ANSWER|\u00e9|1", "\xff\xfe"):
            with self.subTest(line=line):
                self.assertIsNone(hp.parse_device_line(line))

    def test_preflight_flags_arabic_and_too_long_but_passes_clean(self) -> None:
        good = {"id": "ok", "text": "x" * 54, "options": ["y" * 34, "b", "c", "d"]}
        arabic = {"id": "ar", "text": "\u0645\u0627 \u0647\u0648 3 + 2\u061f", "options": ["5", "6", "7", "8"]}
        long_q = {"id": "lq", "text": "x" * 55, "options": ["a", "b", "c", "d"]}
        long_o = {"id": "lo", "text": "ok", "options": ["a", "b", "z" * 35, "d"]}
        result = hp.preflight([good, arabic, long_q, long_o])
        self.assertEqual(sorted(result.errors), ["ar", "lo", "lq"])
        self.assertTrue(any(m.startswith("text") for m in result.errors["ar"]))
        self.assertTrue(any(m.startswith("text") for m in result.errors["lq"]))
        self.assertTrue(any(m.startswith("option C") for m in result.errors["lo"]))

    def test_preflight_warns_on_backslash_and_tilde(self) -> None:
        question = {"id": "w", "text": "path a\\b ~", "options": ["a", "b", "c", "d"]}
        result = hp.preflight([question])
        self.assertEqual(result.errors, {})
        self.assertIn("w", result.warnings)

    def test_line_fits_buffer(self) -> None:
        question = {"id": "i" * 16, "text": "x" * 54, "options": ["y" * 34] * 4}
        self.assertLessEqual(len(hp.format_question(question).encode("ascii")) + 1, hp.LINE_MAX_BYTES)


class FakeSerial:
    """Byte-queue stand-in for serial.Serial (no pyserial needed)."""

    def __init__(self, incoming: bytes = b"") -> None:
        self.rx = bytearray(incoming)
        self.written: list[bytes] = []
        self.closed = 0
        self.fail = False

    def readline(self) -> bytes:
        if self.fail:
            raise OSError("device disconnected")
        index = self.rx.find(b"\n")
        if index < 0:
            time.sleep(0.01)
            data, self.rx = bytes(self.rx), bytearray()
            return data
        data = bytes(self.rx[: index + 1])
        del self.rx[: index + 1]
        return data

    def write(self, data: bytes) -> int:
        if self.fail:
            raise OSError("device disconnected")
        self.written.append(data)
        return len(data)

    def reset_input_buffer(self) -> None:
        pass

    def close(self) -> None:
        self.closed += 1


def make_link(fake: FakeSerial, ready_timeout: float = 1.0) -> sm.SerialManager:
    return sm.SerialManager("COM_TEST", ready_timeout=ready_timeout, serial_factory=lambda *a, **k: fake)


class SerialManagerTests(unittest.TestCase):
    def test_open_waits_for_ready_ignoring_noise(self) -> None:
        link = make_link(FakeSerial(b"\xff\xfegarbage\nREADY\n"))
        link.open()
        link.close()

    def test_open_times_out_without_ready(self) -> None:
        link = make_link(FakeSerial(b"noise\n"), ready_timeout=0.2)
        with self.assertRaises(sm.SerialLinkError):
            link.open()

    def test_read_line_returns_none_on_timeout(self) -> None:
        link = make_link(FakeSerial(b"READY\n"))
        link.open()
        self.assertIsNone(link.read_line(0.1))

    def test_read_line_decodes_ascii_and_strips_crlf(self) -> None:
        fake = FakeSerial(b"READY\n")
        link = make_link(fake)
        link.open()
        fake.rx += b"ANSWER|q1|2\r\n\xff\xfe\n"
        self.assertEqual(link.read_line(0.5), "ANSWER|q1|2")
        garbage = link.read_line(0.5)
        self.assertIsInstance(garbage, str)
        self.assertIsNone(hp.parse_device_line(garbage))

    def test_read_line_joins_a_half_line_across_reads(self) -> None:
        fake = FakeSerial(b"READY\n")
        link = make_link(fake)
        link.open()
        fake.rx += b"NEXT|q"
        self.assertIsNone(link.read_line(0.05))
        fake.rx += b"1\n"
        self.assertEqual(link.read_line(0.5), "NEXT|q1")

    def test_send_line_appends_newline_and_rejects_non_ascii(self) -> None:
        fake = FakeSerial(b"READY\n")
        link = make_link(fake)
        link.open()
        link.send_line("END|1|2")
        self.assertEqual(fake.written, [b"END|1|2\n"])
        with self.assertRaises(ValueError):
            link.send_line("\u0645")
        self.assertEqual(len(fake.written), 1)

    def test_io_error_becomes_serial_link_error(self) -> None:
        fake = FakeSerial(b"READY\n")
        link = make_link(fake)
        link.open()
        fake.fail = True
        with self.assertRaises(sm.SerialLinkError):
            link.read_line(0.1)
        with self.assertRaises(sm.SerialLinkError):
            link.send_line("END|0|0")

    def test_close_is_idempotent(self) -> None:
        fake = FakeSerial(b"READY\n")
        link = make_link(fake)
        link.open()
        link.close()
        link.close()
        self.assertEqual(fake.closed, 1)
        sm.SerialManager("X", serial_factory=lambda *a, **k: fake).close()

    def test_missing_pyserial_message(self) -> None:
        link = sm.SerialManager("COM_TEST")
        with mock.patch.dict(sys.modules, {"serial": None, "serial.tools": None, "serial.tools.list_ports": None}):
            with self.assertRaisesRegex(sm.SerialLinkError, "pip install pyserial"):
                link.open()
            with self.assertRaisesRegex(sm.SerialLinkError, "pip install pyserial"):
                sm.list_ports()


if __name__ == "__main__":
    unittest.main()
