# Arduino Nano Hardware Quiz Mode Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add a separate `hardware_controller.py` mode that plays the existing adaptive quiz on an Arduino Nano (4 buttons, 16x2 I2C LCD, LEDs, buzzer) over USB serial.

**Architecture:** The firmware owns display and timing as a non-blocking state machine; Python owns question selection, grading and saving through the existing `Database` and `QuizEngine`. Pure protocol logic (sanitizing, encoding, parsing, preflight) is isolated in `hardware_protocol.py`, port I/O in `serial_manager.py`, and the quiz loop plus CLI in `hardware_controller.py`, so each part is testable with a fake device.

**Tech Stack:** Python 3.10+, `pyserial` (only new dependency), `unittest` (project style), Arduino C++ with `Wire.h` and "LiquidCrystal I2C" (Frank de Brabander).

**Spec:** `docs/superpowers/specs/2026-12-14-arduino-hardware-mode-design.md`

## Global Constraints

- 9600 baud; one message per line ending `\n`; fields separated by `|`.
- Phase times are fixed: question 10 000 ms, each option 5 000 ms, answer window 10 000 ms, feedback 2 500 ms.
- Buttons A to D on D2 to D5 with `INPUT_PULLUP` (pressed = LOW); green LED D8, red LED D9, active buzzer D10; LCD I2C on A4/A5, address `0x27` with `0x3F` fallback.
- Answer indexes: A=0, B=1, C=2, D=3 (the engine's format).
- No new dependency except `pyserial`; do not touch `ui.py`, `main.py`, `database.py`, `data/`.
- `QuizEngine` changes: only add `start_answer_timer()`.
- Run Python scripts both as `python file.py` and as a package: keep the repo's `try: from .x import ... except ImportError: from x import ...` pattern.
- A timeout is stored as a wrong answer (the database forbids "no answer").
- Never claim hardware tests passed; the sketch is reported "compiled" only if a compiler really ran.

## Review Focus

1. A late `ANSWER|old_id|k` arriving after a timeout or after the next `Q` is ignored and never scored (Task 4).
2. Garbage, half lines or boot noise from the Nano before or between messages never crash the controller (Tasks 2, 3).
3. Question text containing `|`, newlines, tabs or repeated spaces cannot corrupt a protocol line (Task 2).
4. The last question ends with `END|score|answered` and the final count matches the database attempts (Task 4).
5. Unplugging mid-question leaves the session unfinished, closes the port and returns a non-zero exit code (Task 4).

---

### Task 1: Engine answer timer

**Files:**
- Modify: `quiz_engine.py`
- Test: `test_hardware.py` (create)

**Interfaces:**
- Produces: `QuizEngine.start_answer_timer(self) -> None`; raises `RuntimeError("No active question.")` when no question is open.

- [ ] **Step 1: Write failing tests** in `test_hardware.py`, class `EngineTimerTests`, using an in-memory `Database(":memory:")` (create a user, start a 3-question quiz on `"أساسيات Python"`): `test_start_answer_timer_resets_elapsed` patches `quiz_engine.perf_counter` to return 100.0 on `current_question()`, 150.0 on `start_answer_timer()`, 152.5 on `submit(0)`, then asserts the saved attempt's elapsed is 2.5 (read it with `database.get_attempts(user_id, session_id=engine.session_id)[0]["elapsed_seconds"]`); `test_start_answer_timer_without_question_raises` asserts `RuntimeError` on a fresh engine.
- [ ] **Step 2:** Run `python -m unittest test_hardware.EngineTimerTests -v`; expect FAIL (`AttributeError`).
- [ ] **Step 3:** Add `start_answer_timer` to `quiz_engine.py` next to `current_question`, setting `_question_started = perf_counter()`; message text exactly `"No active question."`.
- [ ] **Step 4:** Rerun; expect PASS. Run `python -m unittest test_quiz_master` (14 tests still pass).
- [ ] **Step 5:** Commit `Add QuizEngine.start_answer_timer`.

### Task 2: Protocol module (pure functions)

**Files:**
- Create: `hardware_protocol.py`
- Test: `test_hardware.py` (class `ProtocolTests`)

**Interfaces:**
- Produces (constants, ms): `COLS=16`, `QUESTION_PHASE_MS=10000`, `OPTION_PHASE_MS=5000`, `ANSWER_WINDOW_MS=10000`, `FEEDBACK_MS=2500`, `SCROLL_STEP_MS=250`, `QUESTION_MAX_CHARS = COLS + QUESTION_PHASE_MS // SCROLL_STEP_MS - 2` (54), `OPTION_MAX_CHARS = COLS + OPTION_PHASE_MS // SCROLL_STEP_MS - 2` (34), `LINE_MAX_BYTES=256`.
- Produces: `sanitize_field(text: str) -> str`; `format_question(q: dict) -> str`; `format_result(question_id: str, correct: bool, score: int, answered: int, correct_index: int) -> str`; `format_end(score: int, total: int) -> str`; `@dataclass(frozen=True) DeviceEvent(kind: str, question_id: str | None = None, index: int | None = None)`; `parse_device_line(line: str) -> DeviceEvent | None` (kinds `READY`, `ANSWER_READY`, `ANSWER`, `TIMEOUT`, `NEXT`; `None` for anything malformed, wrong field count, index outside 0 to 3, non-ASCII); `@dataclass Preflight(errors: dict[str, list[str]], warnings: dict[str, list[str]])`; `preflight(questions: list[dict]) -> Preflight`.

- [ ] **Step 1: Write failing tests** (`ProtocolTests`): `test_sanitize_replaces_pipe_newline_tab_and_collapses_spaces` (`"a|b\n c\t\td"` becomes `"a/b c d"`); `test_format_question_matches_spec` (`"Q|bas-e-001|What is 3 + 2?|5|6|32|1"`); `test_format_result_and_end` (`"RESULT|x|1|3|4|2"`, `"END|3|4"`, `correct` False gives `0`); `test_parse_valid_lines` for each kind including `ANSWER|x|3`; `test_parse_rejects_malformed` for `""`, `"ANSWER|x"`, `"ANSWER|x|4"`, `"ANSWER|x|a"`, `"ANSWER_READY"`, `"garbage"`, `"READY|extra"`, a line with a non-ASCII character; `test_preflight_flags_arabic_and_too_long_but_passes_clean` (Arabic text, a 55-char question, a 35-char option are errors keyed by question id; a 54-char question and 34-char option pass; message names which field); `test_preflight_warns_on_backslash_and_tilde`; `test_line_fits_buffer` (a worst-case valid question serializes within `LINE_MAX_BYTES`).
- [ ] **Step 2:** Run `python -m unittest test_hardware.ProtocolTests -v`; expect FAIL (import error).
- [ ] **Step 3:** Implement the module. Sanitize: replace `|` with `/`, collapse any whitespace run into one space, strip. Preflight checks the sanitized text: printable ASCII only (0x20 to 0x7E), question at most `QUESTION_MAX_CHARS`, each option at most `OPTION_MAX_CHARS`, no empty field.
- [ ] **Step 4:** Rerun; expect PASS.
- [ ] **Step 5:** Commit `Add hardware protocol module`.

### Task 3: Serial manager

**Files:**
- Create: `serial_manager.py`
- Test: `test_hardware.py` (class `SerialManagerTests`)

**Interfaces:**
- Consumes: `parse_device_line` from Task 2 (to recognize `READY`).
- Produces: `class SerialLinkError(Exception)`; `class SerialManager(port: str, baud: int = 9600, ready_timeout: float = 10.0, serial_factory: Callable[..., Any] | None = None)` with `open() -> None`, `read_line(timeout: float) -> str | None`, `send_line(line: str) -> None`, `close() -> None` (idempotent); `list_ports() -> list[str]`.

- [ ] **Step 1: Write failing tests** with a `FakeSerial` (a byte queue; `readline`, `write`, `close`, `reset_input_buffer`, a `fail` flag that raises `serial.SerialException`-like `OSError`; import-free so pyserial is not needed): `test_open_waits_for_ready_ignoring_noise` (queue `b"\xff\xfegarbage\nREADY\n"`); `test_open_times_out_without_ready` (raises `SerialLinkError`, uses `ready_timeout=0.2`); `test_read_line_returns_none_on_timeout`; `test_read_line_decodes_ascii_and_strips_crlf`; `test_send_line_appends_newline_and_rejects_non_ascii`; `test_io_error_becomes_serial_link_error` for read and write; `test_close_is_idempotent`; `test_missing_pyserial_message` (no factory and `serial` not importable gives a `SerialLinkError` that contains `pip install pyserial`).
- [ ] **Step 2:** Run; expect FAIL (import error).
- [ ] **Step 3:** Implement. Import `serial` lazily inside `open`; default factory `serial.Serial(port, baud, timeout=0.1)`; after opening, `reset_input_buffer()` and poll lines until `READY` or the deadline; wrap `OSError` and `serial.SerialException` into `SerialLinkError`; `list_ports` uses `serial.tools.list_ports.comports()`.
- [ ] **Step 4:** Rerun; expect PASS.
- [ ] **Step 5:** Commit `Add serial manager`.

### Task 4: Controller loop and CLI

**Files:**
- Create: `hardware_controller.py`
- Test: `test_hardware.py` (classes `ControllerTests`, `CliTests`)

**Interfaces:**
- Consumes: Task 1 `engine.start_answer_timer`; Task 2 formatters, `parse_device_line`, `preflight`; Task 3 `SerialManager`, `SerialLinkError`, `list_ports`; existing `Database.list_users`, `create_user`, `list_topics`, `get_questions(topic)`, `QuizEngine.start/current_question/submit/finish`.
- Produces: exit codes `EXIT_OK=0`, `EXIT_USAGE=2`, `EXIT_PREFLIGHT=3`, `EXIT_LINK=4`; `run_quiz(link, database, engine, user_id: int, topic: str, count: int, log: Callable[[str], None] = print, device_timeout_s: float = 90.0) -> tuple[int, int]` returning `(score, answered)` (raises `SerialLinkError` on disconnect or device silence; calls nothing that finishes the session in that case); `main(argv: list[str] | None = None) -> int`. CLI flags: `--port` (required unless `--list-ports`), `--user` (required), `--topic` (required, exact), `--count` (default 10), `--ready-timeout` (default 10), `--list-ports`.
- Test helper (in the test file): `FakeArduino(answers: list[int | None])` implementing `send_line`/`read_line`; on `Q|id|...` it queues `ANSWER_READY|id` then `ANSWER|id|k` (or `TIMEOUT|id` when the planned answer is `None`); on `RESULT|id|...` it queues `NEXT|id`; it records every line sent; optional `inject` lines (stale or garbage) and `disconnect_after: int` that raises `SerialLinkError`.

- [ ] **Step 1: Write failing tests** using a small in-memory bank built through `Database(":memory:")` with a temporary questions file (3 ASCII questions, one easy/medium/hard) so tests do not depend on the real bank: `test_full_quiz_correct_and_wrong_scores_and_saves` (answers right, wrong, right: returns `(2, 3)`, three attempts saved, last sent line is `END|2|3`); `test_answer_index_maps_a_to_d` (button 3 is stored as `selected_index` 3); `test_timeout_saved_as_wrong_answer` (`None` answer: `is_correct` false saved, RESULT has `correct=0`); `test_stale_and_duplicate_answers_ignored` (inject `ANSWER|old|0` and a second `ANSWER|current|1` after the first; only the first is submitted; attempts equal 3); `test_garbage_lines_ignored`; `test_answer_timer_starts_on_answer_ready` (patch `engine.start_answer_timer` with a recording wrapper; called once per question, after `Q` and before `submit`); `test_disconnect_midquiz_leaves_session_unfinished` (`SerialLinkError` propagates; the session row has no finished time; port closed by `main`); `test_main_preflight_refuses_arabic_topic_and_lists_ids` (returns `EXIT_PREFLIGHT`, prints ids, sends nothing); `test_main_unknown_topic_lists_valid_topics` (`EXIT_USAGE`); `test_main_creates_missing_user_and_reuses_existing`; `test_main_returns_link_exit_code_on_ready_timeout`.
- [ ] **Step 2:** Run `python -m unittest test_hardware.ControllerTests test_hardware.CliTests -v`; expect FAIL (import error).
- [ ] **Step 3:** Implement. Loop per question: `current_question()`, send `format_question`, wait (bounded by `device_timeout_s`) for `ANSWER_READY` with the current id, call `start_answer_timer()`, wait for `ANSWER` or `TIMEOUT` for the current id (ignore everything else, log ignored lines), then `submit(index)`, where a timeout submits `(correct_index + 1) % 4` using the correct index from `database.get_questions(topic)` loaded once and keyed by id (do not read engine private state). Send `format_result` with the running correct count, wait for `NEXT|id`, then continue or, when `result["finished"]`, send `format_end(score, answered)`. `main` order: parse args, `--list-ports`, open database, validate topic against `list_topics`, run `preflight` on the topic's questions (print errors by id, print warnings, refuse on errors), find or create the user (case-insensitive name match on `list_users`, notice printed when created), `engine.start`, open `SerialManager`, `run_quiz`, always close the port and database, map errors to exit codes. On `SerialLinkError` do not call `engine.finish()`.
- [ ] **Step 4:** Rerun; expect PASS; run the whole suite `python -m unittest discover -s . -p "test_*.py"` and expect all green.
- [ ] **Step 5:** Commit `Add hardware controller`.

### Task 5: Arduino firmware

**Files:**
- Create: `Arduino/quiz_master.ino`
- Test: `test_hardware.py` (class `FirmwareTests`)

**Interfaces:**
- Consumes: protocol and constants from Task 2.
- Produces: a sketch that sends `READY` on boot and implements the states IDLE, SHOW_QUESTION, SHOW_OPTION_A to D, WAIT_ANSWER, WAIT_RESULT, SHOW_FEEDBACK, SHOW_FINAL.

- [ ] **Step 1: Write failing tests** (`FirmwareTests`): `test_firmware_constants_match_python` parses `#define` lines for `QUESTION_PHASE_MS`, `OPTION_PHASE_MS`, `ANSWER_WINDOW_MS`, `FEEDBACK_MS`, `SCROLL_STEP_MS`, `LINE_MAX_BYTES` and asserts each equals the Python constant; `test_firmware_pins_and_baud` asserts D2 to D5, D8, D9, D10 and `Serial.begin(9600)` appear; `test_firmware_has_no_long_delay` asserts no `delay(` call with an argument above 50.
- [ ] **Step 2:** Run `python -m unittest test_hardware.FirmwareTests -v`; expect FAIL (file missing).
- [ ] **Step 3:** Write the sketch. Fixed `char` buffers (no `String`), line reader that discards over-long lines, `millis()` timing, 25 ms debounce, buttons read only in WAIT_ANSWER and only the first press accepted, question on two rows when 32 characters or fewer and scrolling on one row otherwise at `SCROLL_STEP_MS`, option as `Option X:` plus scrolling text, auto I2C scan between `0x27` and `0x3F`, feedback: green LED plus one short beep for correct, red LED plus two long beeps for wrong, message plus the correct answer letter, LEDs and buzzer off afterwards, then `NEXT|id`; `END` shows `Score: c/t` and stays until the next `Q`; in WAIT_RESULT show "No PC reply" after 5 s and wait for the next `Q`.
- [ ] **Step 4:** Rerun; expect PASS. Then check for a compiler: if `arduino-cli` exists, run `arduino-cli compile --fqbn arduino:avr:nano Arduino` after installing the LiquidCrystal I2C library; if none can be obtained, record "not compiled" for the README and final report.
- [ ] **Step 5:** Commit `Add Arduino Nano firmware`.

### Task 6: README, dependency note, full verification

**Files:**
- Modify: `README.md`

- [ ] **Step 1:** Add a "وضع Arduino Nano" section (Arabic, matching the README): wiring table, required libraries (LiquidCrystal I2C by Frank de Brabander), `python -m pip install pyserial`, upload steps (Arduino IDE: board Arduino Nano, processor ATmega328P or Old Bootloader, correct port), the run command with `--port COM3 --user "Zero" --topic "<exact topic>" --count 10`, `--list-ports`, text limits (54 and 34 characters, ASCII only), timeout rule, "close the Serial Monitor before running", test command, and what was and was not tested (mocked only; firmware compile status stated truthfully).
- [ ] **Step 2:** Run `python -m unittest discover -s . -p "test_*.py" -v` (all pass), `python -c "import quiz_engine, database, reports"` with `tkinter` blocked (engine still imports without it), `python hardware_controller.py --help` (prints usage in a clean environment without pyserial installed).
- [ ] **Step 3:** Commit `Document hardware mode`. Do not push until Fady asks.
