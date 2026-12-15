"""PC side of the Arduino Nano quiz: python hardware_controller.py --port COM3 --user NAME --topic TOPIC"""

from __future__ import annotations

import argparse
import sys
from typing import Any, Callable

try:
    from .database import Database
    from .hardware_protocol import (
        DeviceEvent,
        format_end,
        format_question,
        format_result,
        parse_device_line,
        preflight,
    )
    from .quiz_engine import QuizEngine
    from .serial_manager import SerialLinkError, SerialManager, list_ports
except ImportError:
    from database import Database
    from hardware_protocol import (
        DeviceEvent,
        format_end,
        format_question,
        format_result,
        parse_device_line,
        preflight,
    )
    from quiz_engine import QuizEngine
    from serial_manager import SerialLinkError, SerialManager, list_ports

EXIT_OK = 0
EXIT_USAGE = 2
EXIT_PREFLIGHT = 3
EXIT_LINK = 4


def _wait_for(
    link: Any,
    accept: Callable[[DeviceEvent], bool],
    timeout_s: float,
    log: Callable[[str], None],
    what: str,
) -> DeviceEvent:
    """Read until an accepted event arrives; everything else is logged and ignored."""
    import time

    deadline = time.monotonic() + timeout_s
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise SerialLinkError(f"Arduino went silent while waiting for {what}.")
        line = link.read_line(min(remaining, 0.5))
        if line is None:
            continue
        event = parse_device_line(line)
        if event is not None and accept(event):
            return event
        log(f"ignored: {line!r}")


def run_quiz(
    link: Any,
    database: Any,
    engine: Any,
    user_id: int,
    topic: str,
    count: int,
    log: Callable[[str], None] = print,
    device_timeout_s: float = 90.0,
) -> tuple[int, int]:
    """Play one quiz on the device. Returns (score, answered).

    Raises SerialLinkError on disconnect or device silence and, in that case,
    leaves the session unfinished so it can be resumed or inspected.
    """
    correct_by_id = {q["id"]: q["correct_index"] for q in database.get_questions(topic)}
    question = engine.start(user_id, topic, count) if engine.session_id is None else engine.current_question()
    score = 0
    answered = 0
    while question:
        qid = question["id"]
        link.send_line(format_question(question))
        _wait_for(link, lambda e: e.kind == "ANSWER_READY" and e.question_id == qid,
                  device_timeout_s, log, f"ANSWER_READY for {qid}")
        engine.start_answer_timer()
        event = _wait_for(link, lambda e: e.kind in ("ANSWER", "TIMEOUT") and e.question_id == qid,
                          device_timeout_s, log, f"an answer for {qid}")
        if event.kind == "ANSWER":
            index = event.index
        else:
            index = (correct_by_id[qid] + 1) % 4  # a timeout is stored as a wrong answer
            log(f"{qid}: timeout (saved as wrong)")
        result = engine.submit(index)
        if result["is_correct"]:
            score += 1
        answered = result["answered_count"]
        link.send_line(format_result(qid, result["is_correct"], score, answered, result["correct_index"]))
        _wait_for(link, lambda e: e.kind == "NEXT" and e.question_id == qid,
                  device_timeout_s, log, f"NEXT for {qid}")
        if result["finished"]:
            link.send_line(format_end(score, answered))
            break
        question = engine.current_question()
    return score, answered


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Play the AI Quiz Master on an Arduino Nano.")
    parser.add_argument("--port", help="serial port, e.g. COM3 or /dev/ttyUSB0")
    parser.add_argument("--user", help="player name (created if missing)")
    parser.add_argument("--topic", help="exact topic name")
    parser.add_argument("--count", type=int, default=10, help="number of questions (default 10)")
    parser.add_argument("--ready-timeout", type=float, default=10.0, help="seconds to wait for READY")
    parser.add_argument("--list-ports", action="store_true", help="list serial ports and exit")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return int(exc.code or 0)

    if args.list_ports:
        try:
            ports = list_ports()
        except SerialLinkError as exc:
            print(exc)
            return EXIT_LINK
        print("\n".join(ports) if ports else "No serial ports found.")
        return EXIT_OK
    if not (args.port and args.user and args.topic):
        print("Error: --port, --user and --topic are required.")
        return EXIT_USAGE
    if args.count < 1:
        print("Error: --count must be at least 1.")
        return EXIT_USAGE

    database = Database()
    link: Any = None
    try:
        topics = [t["topic"] for t in database.list_topics()]
        if args.topic not in topics:
            print(f"Unknown topic {args.topic!r}. Valid topics:")
            for name in topics:
                print(f"  {name}")
            return EXIT_USAGE

        report = preflight(database.get_questions(args.topic))
        for qid, messages in report.warnings.items():
            print(f"warning {qid}: " + "; ".join(messages))
        if report.errors:
            print(f"Topic {args.topic!r} has {len(report.errors)} question(s) the LCD cannot show:")
            for qid, messages in report.errors.items():
                print(f"  {qid}: " + "; ".join(messages))
            print("Fix these questions (English, within the length limits) and run again.")
            return EXIT_PREFLIGHT

        wanted = args.user.strip().casefold()
        user = next((u for u in database.list_users() if u["name"].casefold() == wanted), None)
        if user is None:
            user = database.create_user(args.user)
            print(f"Created new user {user['name']!r}.")

        engine = QuizEngine(database)
        link = SerialManager(args.port, ready_timeout=args.ready_timeout)
        link.open()  # before engine.start, so a dead port leaves no empty session
        print("Arduino ready. Starting quiz.")
        score, answered = run_quiz(link, database, engine, user["id"], args.topic, args.count)
        print(f"Done: {score}/{answered} correct.")
        return EXIT_OK
    except SerialLinkError as exc:
        print(f"Serial error: {exc}")
        return EXIT_LINK
    except ValueError as exc:
        print(f"Error: {exc}")
        return EXIT_USAGE
    finally:
        if link is not None:
            link.close()
        database.close()


if __name__ == "__main__":
    sys.exit(main())
