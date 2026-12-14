# Arduino Nano hardware quiz mode: design

Date: 2026-12-14. Status: awaiting Fady's approval (not yet committed).

## Intent and why

Fady wants to answer AI Quiz Master questions with four physical buttons on an
Arduino Nano and read them on a 16x2 I2C LCD, as a live demonstration of the
course project. The existing adaptive engine must keep choosing questions,
grading, and saving attempts. Hardware is an additional way to play, not a new
quiz engine.

## Goals

- A separate command, `python hardware_controller.py --port COM3 --user "Zero" --topic "<exact topic>" --count 10`, runs a full quiz on the device.
- Per question the device runs: question 10 s, options A to D 5 s each, then a 10 s answer window, then 2.5 s feedback (LEDs, buzzer, message with the correct answer). Fady changed the question and option times from the original 5 s and 3 s. About 42.5 s per question, so a 10-question quiz takes about 7 minutes.
- The existing `Database` and `QuizEngine` grade, save and select questions. No quiz logic is duplicated.
- Response time is measured from the moment the answer window opens.
- The final score stays on the LCD until a new quiz starts or the device resets.

## Non-goals

- Arabic or any non-ASCII text on the LCD. Fady is converting the question bank to English himself; there is no `hardware_display.json` and no translation layer.
- Changes to Tkinter (`ui.py`, `main.py`), the database schema or loader, the scoring or difficulty rules, or question content.
- Reconnecting to a unplugged Arduino mid-quiz.

## Anti-goals (a failure even if it technically works)

- Garbled or truncated question text on the LCD.
- One press scored twice, or a stale message from an earlier question scored for the current one.
- Response time that includes the seconds spent scrolling the question.
- Claiming hardware tests passed when only mocked tests ran.

## Constraints

- Python 3.10+, `pyserial` as the only new dependency. 9600 baud, line protocol exactly as in Fady's spec.
- Nano (2 KB RAM): no `String` heap churn, fixed buffers, no long `delay()`, serial read never blocked by scrolling.
- The Nano resets when the serial port opens, so Python waits for `READY`.
- `attempts.selected_index` must be 0 to 3 (database `CHECK`), and `QuizEngine.submit` rejects anything else.
- The bank is 330 questions, 187 of them multi-line code. The text must be flattened for the LCD.

## Approaches considered

1. **Firmware runs the display and timing; Python picks questions and grades (chosen).** Matches the protocol in the spec, so USB jitter cannot disturb the 5/3/10 s timings.
2. Python drives every screen and timer, Arduino is a dumb display. Rejected: serial hiccups would distort timings and it contradicts the non-blocking firmware requirement.
3. Hardware mode inside the Tkinter app. Rejected: mixes two interfaces and risks the original GUI.

## Design

**New files:** `Arduino/quiz_master.ino`, `serial_manager.py`, `hardware_controller.py`, `test_hardware.py`.
**Changed files:** `quiz_engine.py` (add `start_answer_timer()`, nothing else), `README.md` (wiring, libraries, commands, tests).
**Untouched:** `ui.py`, `main.py`, `database.py`, `data/`.

**Flow per question (Python):**
1. `engine.current_question()`, then send `Q|id|text|A|B|C|D`.
2. On `ANSWER_READY|id`: `engine.start_answer_timer()`.
3. On `ANSWER|id|index`: `engine.submit(index)`. On `TIMEOUT|id`: record a wrong answer (see calls below).
4. Send `RESULT|id|correct|score|answered_count|correct_index`.
5. On `NEXT|id`: next question, or `END|score|total` when `result["finished"]`.

Messages whose id is not the current question's id, repeated answers, and malformed lines are logged and ignored. Each question accepts exactly one answer.

**Preflight (before the quiz starts):** the controller scans every question of the chosen topic. It refuses to start, listing the ids, if any text or option has a character outside printable ASCII, or is longer than the firmware buffers allow after flattening. Nothing is silently truncated.

**Firmware:** non-blocking state machine with the states from the spec (IDLE, SHOW_QUESTION, SHOW_OPTION_A to D, WAIT_ANSWER, WAIT_RESULT, SHOW_FEEDBACK, SHOW_FINAL), `millis()` timing, 25 ms button debounce, buttons ignored outside WAIT_ANSWER, first valid press wins, scrolling for text over 16 characters, LEDs and buzzer reset after feedback.

**Sanitizing:** newlines and runs of whitespace become one space; `|` becomes `/` in transmitted fields (the protocol delimiter), which changes `||` to `//` in a few JavaScript questions. Preflight warns about characters the standard LCD ROM draws differently (`\` and `~`).

**Failure handling:** a serial error mid-quiz stops the run, leaves the session unfinished in the database (it stays resumable in the GUI), closes the port and exits with a clear message and non-zero code. Port, topic and user errors print clear messages (including the list of valid topics or ports).

## Calls I made (Fady can change any of these)

- A timeout is recorded as a wrong answer by submitting an index that is not the correct one, because the schema forbids "no answer". The controller log marks it as a timeout.
- `--user` that does not exist is created (with a printed notice); an existing one is reused.
- LCD address defaults to `0x27`, with `0x3F` as a fallback; library is "LiquidCrystal I2C" by Frank de Brabander.
- Extra options: `--list-ports`, `--ready-timeout` (default 10 s).
- Question ids are plain strings such as `bas-e-001`, so they are safe inside the protocol.
- Every run starts a fresh session with `engine.start`; any older unfinished session of that user is left alone (attempts are unique per session and question, so nothing doubles up).
- Preflight scans only the chosen topic. Tests use their own small in-memory bank, so they do not depend on the English conversion; the real demo does.

## Protocol and hardware (from Fady's spec, repeated so this document stands alone)

9600 baud, UTF-8/ASCII lines ending in `\n`, fields separated by `|`.

| Direction | Message |
|---|---|
| Arduino to Python | `READY` after boot; `ANSWER_READY\|id` when the four options are shown; `ANSWER\|id\|0-3`; `TIMEOUT\|id`; `NEXT\|id` after feedback |
| Python to Arduino | `Q\|id\|text\|A\|B\|C\|D`; `RESULT\|id\|correct\|score\|answered_count\|correct_index`; `END\|score\|total` |

`correct` is 1 or 0; `score` is the number of correct answers so far; indexes A to D are 0 to 3.
Pins: buttons A to D on D2 to D5 (`INPUT_PULLUP`, pressed = LOW), green LED D8, red LED D9, active buzzer D10, LCD I2C on A4 (SDA) and A5 (SCL).
If `RESULT` never arrives while the device is in WAIT_RESULT, the firmware shows a "no reply from PC" message after 5 s and waits for the next `Q` (call by the builder).

## Decision: fixed phase times, long text is refused (Fady, 2026-12-14)

Phase times are fixed at 10 s per question and 5 s per option; they never stretch. Scrolling runs at a readable pace (about 250 to 300 ms per character step) and shows the whole text once within the phase. The question uses both LCD rows (up to 32 characters shown statically, longer text scrolls on one row, roughly 55 characters at most in 10 s). Each option shows "Option X:" on row 1 and the text on row 2, so options are limited to roughly 32 characters in 5 s. Preflight computes the exact limits from the firmware constants and lists every question that exceeds them, so Fady can shorten them while converting the bank to English.

## Testing

Mocked serial with a scripted fake Arduino, covering: message parsing, index mapping A to D = 0 to 3, wrong answer, duplicate and stale answers, timeout, preflight rejection of non-ASCII text, final score, disconnection, plus the existing 14 engine tests. The sketch will be compile-checked only if an Arduino toolchain can be obtained here; otherwise it is reported as not compiled. Nothing is claimed as tested on the real board.

## Left to the builder

Exact buffer and text length limits (sized from the real bank and the Nano's RAM), buzzer patterns, LCD layout of feedback and final screens, log wording.
