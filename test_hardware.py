"""Hardware-mode tests (mocked serial): python -m unittest test_hardware -v"""

from __future__ import annotations

import contextlib
import io
import json
import random
import re
import sys
import tempfile
from pathlib import Path
import time
import unittest
from unittest import mock

import hardware_protocol as hp
import hardware_controller as hc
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


def _q(qid: str, topic: str, difficulty: int, text: str, options: list[str], correct: int) -> dict:
    return {"id": qid, "subject_group": "G", "topic": topic, "difficulty": difficulty, "text": text,
            "options": options, "correct_index": correct, "explanation": "because"}


TOPIC = "Test Topic"
ARABIC_TOPIC = "\u0645\u0648\u0636\u0648\u0639"


def make_database(extra: list[dict] | None = None) -> Database:
    bank = [
        _q("t-e-1", TOPIC, 1, "What is 1 + 1?", ["2", "3", "4", "5"], 0),
        _q("t-m-1", TOPIC, 2, "What is 2 * 3?", ["5", "6", "7", "8"], 1),
        _q("t-h-1", TOPIC, 3, "Pipe | and  spaces\ttab", ["a|b", "c", "d", "e"], 2),
        _q("ar-1", ARABIC_TOPIC, 1, "\u0645\u0627 \u0647\u0648\u061f", ["1", "2", "3", "4"], 0),
    ] + (extra or [])
    handle = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8")
    json.dump(bank, handle)
    handle.close()
    return Database(":memory:", questions_path=handle.name)


class FakeArduino:
    """Scripted device: answers[i] is the button (0-3) for question i, or None for a timeout."""

    def __init__(self, answers, inject=None, noise=None, disconnect_after=None) -> None:
        self.answers = list(answers)
        self.inject = list(inject or [])
        self.queue: list[str] = list(noise or [])
        self.sent: list[str] = []
        self.disconnect_after = disconnect_after
        self.opened = 0
        self.closed = 0
        self.asked = 0

    def open(self) -> None:
        self.opened += 1

    def close(self) -> None:
        self.closed += 1

    def send_line(self, line: str) -> None:
        if self.disconnect_after is not None and len(self.sent) >= self.disconnect_after:
            raise sm.SerialLinkError("unplugged")
        self.sent.append(line)
        parts = line.split("|")
        if parts[0] == "Q":
            qid = parts[1]
            answer = self.answers[self.asked]
            self.asked += 1
            self.queue.append(f"ANSWER_READY|{qid}")
            self.queue.append(f"ANSWER|{qid}|{answer}" if answer is not None else f"TIMEOUT|{qid}")
            self.queue.extend(text.format(id=qid) for text in self.inject)
        elif parts[0] == "RESULT":
            self.queue.append(f"NEXT|{parts[1]}")

    def read_line(self, timeout: float):
        if self.disconnect_after is not None and len(self.sent) >= self.disconnect_after:
            raise sm.SerialLinkError("unplugged")
        return self.queue.pop(0) if self.queue else None


def correct_of(database: Database, qid: str) -> int:
    return next(q["correct_index"] for q in database.get_questions(TOPIC) if q["id"] == qid)


class ControllerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.database = make_database()
        self.user = self.database.create_user("Fady")["id"]
        self.engine = QuizEngine(self.database, random.Random(1))

    def run_quiz(self, device, count=3, **kwargs):
        return hc.run_quiz(device, self.database, self.engine, self.user, TOPIC, count,
                           log=lambda _m: None, device_timeout_s=0.05, **kwargs)

    def attempts(self):
        return self.database.get_attempts(self.user, session_id=self.engine.session_id)

    def test_full_quiz_correct_and_wrong_scores_and_saves(self) -> None:
        class Smart(FakeArduino):
            # answers right, wrong, right regardless of which question the engine picks
            def send_line(inner, line):
                if line.startswith("Q|"):
                    qid = line.split("|")[1]
                    right = correct_of(self.database, qid)
                    inner.answers = [right if inner.asked != 1 else (right + 1) % 4] * 3
                FakeArduino.send_line(inner, line)

        device = Smart([0, 0, 0])
        self.assertEqual(self.run_quiz(device), (2, 3))
        self.assertEqual(len(self.attempts()), 3)
        self.assertEqual(device.sent[-1], "END|2|3")
        self.assertIsNotNone(self.database.get_session(self.engine.session_id)["finished_at"])

    def test_answer_index_maps_a_to_d(self) -> None:
        self.run_quiz(FakeArduino([3, 3, 3]))
        self.assertEqual([a["selected_index"] for a in self.attempts()], [3, 3, 3])

    def test_timeout_saved_as_wrong_answer(self) -> None:
        device = FakeArduino([None, None, None])
        self.assertEqual(self.run_quiz(device), (0, 3))
        self.assertTrue(all(a["is_correct"] == 0 for a in self.attempts()))
        results = [line for line in device.sent if line.startswith("RESULT|")]
        self.assertEqual(len(results), 3)
        self.assertTrue(all(line.split("|")[2] == "0" for line in results))

    def test_stale_and_duplicate_answers_ignored(self) -> None:
        device = FakeArduino([0, 0, 0], inject=["ANSWER|old|0", "ANSWER|{id}|1", "TIMEOUT|{id}"])
        self.assertEqual(self.run_quiz(device)[1], 3)
        attempts = self.attempts()
        self.assertEqual(len(attempts), 3)
        self.assertEqual([a["selected_index"] for a in attempts], [0, 0, 0])

    def test_garbage_lines_ignored(self) -> None:
        device = FakeArduino([0, 1, 2], noise=["\ufffd\ufffd", "", "ANSWER|", "READY", "ANSWER|x|9", "Q|junk"])
        self.assertEqual(self.run_quiz(device)[1], 3)
        self.assertEqual(len(self.attempts()), 3)

    def test_answer_timer_starts_on_answer_ready(self) -> None:
        events: list[str] = []
        device = FakeArduino([0, 0, 0])
        original_send, original_submit = device.send_line, self.engine.submit
        original_timer = self.engine.start_answer_timer

        def send(line: str) -> None:
            events.append(line.split("|")[0])
            original_send(line)

        def timer() -> None:
            events.append("TIMER")
            original_timer()

        def submit(index: int):
            events.append("SUBMIT")
            return original_submit(index)

        device.send_line = send
        with mock.patch.object(self.engine, "start_answer_timer", timer), \
                mock.patch.object(self.engine, "submit", submit):
            self.run_quiz(device)
        self.assertEqual(events.count("TIMER"), 3)
        for first, second in zip(events, events[1:]):
            if first == "Q":
                self.assertEqual(second, "TIMER")
            if first == "TIMER":
                self.assertEqual(second, "SUBMIT")

    def test_disconnect_midquiz_leaves_session_unfinished(self) -> None:
        device = FakeArduino([0, 0, 0], disconnect_after=3)
        with self.assertRaises(sm.SerialLinkError):
            self.run_quiz(device)
        self.assertIsNone(self.database.get_session(self.engine.session_id)["finished_at"])

    def test_silent_device_raises_link_error(self) -> None:
        class Mute(FakeArduino):
            def send_line(inner, line):
                inner.sent.append(line)

        with self.assertRaises(sm.SerialLinkError):
            self.run_quiz(Mute([0]))


class CliTests(unittest.TestCase):
    def setUp(self) -> None:
        self.database = make_database()
        self.database.close = lambda: None  # main() closes it; keep it readable for asserts
        self.device = FakeArduino([0, 0, 0])

    def call(self, *argv: str, device=None, open_error=None):
        device = device or self.device

        def factory(port, baud=9600, ready_timeout=10.0, **_k):
            device.port = port
            if open_error:
                device.open = lambda: (_ for _ in ()).throw(open_error)
            return device

        out = io.StringIO()
        with mock.patch.object(hc, "Database", lambda *a, **k: self.database), \
                mock.patch.object(hc, "SerialManager", factory), \
                contextlib.redirect_stdout(out):
            code = hc.main(list(argv))
        return code, out.getvalue()

    def test_main_runs_quiz_and_closes_port(self) -> None:
        code, _out = self.call("--port", "COM9", "--user", "Fady", "--topic", TOPIC, "--count", "3")
        self.assertEqual(code, hc.EXIT_OK)
        self.assertEqual(self.device.port, "COM9")
        self.assertEqual(self.device.closed, 1)
        self.assertTrue(self.device.sent[-1].startswith("END|"))

    def test_main_preflight_refuses_arabic_topic_and_lists_ids(self) -> None:
        code, out = self.call("--port", "COM9", "--user", "Fady", "--topic", ARABIC_TOPIC)
        self.assertEqual(code, hc.EXIT_PREFLIGHT)
        self.assertIn("ar-1", out)
        self.assertEqual(self.device.sent, [])
        self.assertEqual(self.device.opened, 0)

    def test_main_unknown_topic_lists_valid_topics(self) -> None:
        code, out = self.call("--port", "COM9", "--user", "Fady", "--topic", "nope")
        self.assertEqual(code, hc.EXIT_USAGE)
        self.assertIn(TOPIC, out)
        self.assertEqual(self.device.opened, 0)

    def test_main_creates_missing_user_and_reuses_existing(self) -> None:
        self.call("--port", "P", "--user", "Newbie", "--topic", TOPIC, "--count", "3")
        self.assertEqual([u["name"] for u in self.database.list_users()], ["Newbie"])
        self.device = FakeArduino([0, 0, 0])
        _code, out = self.call("--port", "P", "--user", "newbie", "--topic", TOPIC, "--count", "3")
        self.assertEqual(len(self.database.list_users()), 1)
        self.assertNotIn("Created", out)

    def test_main_returns_link_exit_code_on_ready_timeout(self) -> None:
        code, _out = self.call("--port", "P", "--user", "Fady", "--topic", TOPIC,
                               open_error=sm.SerialLinkError("no READY"))
        self.assertEqual(code, hc.EXIT_LINK)
        self.assertEqual(self.device.closed, 1)
        self.assertEqual(self.database.list_open_sessions(1) if self.database.list_users() else [], [])

    def test_main_disconnect_returns_link_code_and_keeps_session_open(self) -> None:
        device = FakeArduino([0, 0, 0], disconnect_after=3)
        code, _out = self.call("--port", "P", "--user", "Fady", "--topic", TOPIC, "--count", "3", device=device)
        self.assertEqual(code, hc.EXIT_LINK)
        self.assertEqual(device.closed, 1)
        user = self.database.list_users()[0]["id"]
        self.assertEqual(len(self.database.list_open_sessions(user)), 1)

    def test_main_usage_errors(self) -> None:
        self.assertEqual(self.call("--user", "Fady", "--topic", TOPIC)[0], hc.EXIT_USAGE)
        self.assertEqual(self.call("--port", "P", "--user", "Fady", "--topic", TOPIC, "--count", "0")[0], hc.EXIT_USAGE)


SKETCH = Path(__file__).resolve().parent / "Arduino" / "quiz_master.ino"


class FirmwareTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.code = SKETCH.read_text(encoding="utf-8") if SKETCH.exists() else ""

    def setUp(self) -> None:
        if not self.code:
            self.fail(f"sketch missing: {SKETCH}")

    def define(self, name: str) -> str:
        match = re.search(rf"^\s*#define\s+{name}\s+(\S+)", self.code, re.M)
        self.assertIsNotNone(match, f"#define {name} not found")
        return match.group(1)

    def test_firmware_constants_match_python(self) -> None:
        for name in ("QUESTION_PHASE_MS", "OPTION_PHASE_MS", "ANSWER_WINDOW_MS", "FEEDBACK_MS",
                     "SCROLL_STEP_MS", "LINE_MAX_BYTES"):
            with self.subTest(name=name):
                value = int(re.match(r"\d+", self.define(name)).group(0))
                self.assertEqual(value, getattr(hp, name))

    def test_firmware_pins_and_baud(self) -> None:
        pins = {"BTN_A_PIN": "2", "BTN_B_PIN": "3", "BTN_C_PIN": "4", "BTN_D_PIN": "5",
                "LED_GREEN_PIN": "8", "LED_RED_PIN": "9", "BUZZER_PIN": "10"}
        for name, pin in pins.items():
            with self.subTest(name=name):
                self.assertEqual(self.define(name), pin)
        self.assertIn("Serial.begin(9600)", self.code)
        self.assertIn("INPUT_PULLUP", self.code)
        self.assertEqual(self.define("DEBOUNCE_MS"), "25")

    def test_firmware_has_no_long_delay(self) -> None:
        for argument in re.findall(r"\bdelay\s*\(\s*(\d+)", self.code):
            self.assertLessEqual(int(argument), 50)
        self.assertNotRegex(self.code, r"\bdelay\s*\(\s*[A-Za-z_]")

    def test_firmware_uses_fixed_buffers_and_states(self) -> None:
        self.assertNotRegex(self.code, r"\bString\b")
        for token in ("IDLE", "SHOW_QUESTION", "SHOW_OPTION_A", "SHOW_OPTION_D", "WAIT_ANSWER",
                      "WAIT_RESULT", "SHOW_FEEDBACK", "SHOW_FINAL", "0x27", "0x3F", "No PC reply",
                      "Option ", "READY", "ANSWER_READY", "TIMEOUT", "NEXT", "LiquidCrystal_I2C"):
            with self.subTest(token=token):
                self.assertIn(token, self.code)

    def test_next_is_sent_after_all_lcd_drawing(self) -> None:
        """Slow I2C drawing after NEXT would overflow the 64-byte RX buffer when Q arrives."""
        start = self.code.index("case SHOW_FEEDBACK:", self.code.index("void loop()"))
        block = self.code[start:self.code.index("default:", start)]
        next_at = block.index('sendSimple(F("NEXT"))')
        self.assertNotIn("clearRows(", block[next_at:])
        self.assertNotIn("enterState(", block[next_at:])
        self.assertNotIn("printRow(", block[next_at:])

    def test_late_result_is_still_accepted_after_no_pc_reply(self) -> None:
        start = self.code.index("static void handleResult")
        body = self.code[start:self.code.index("static void handleEnd", start)]
        conditions = [line for line in body.splitlines() if line.strip().startswith("if (") and "return;" in line]
        self.assertTrue(conditions)
        self.assertFalse(any("noReplyShown" in line for line in conditions))
        self.assertIn("noReplyShown = false", body)


if __name__ == "__main__":
    unittest.main()
